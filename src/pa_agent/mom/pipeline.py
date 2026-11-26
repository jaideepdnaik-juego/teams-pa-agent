"""Meeting -> transcript -> minutes -> DMs. Triggered by Teams' meeting-end event (polled) or the 'mom' command."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal, Protocol

from ..config import Settings
from ..db import Meeting, repo
from ..db.models import utcnow
from ..llm import LLM, LLMError
from .graph import GraphClient, GraphError
from .minutes import render_mom, track_action_items, write_minutes
from .vtt import parse_vtt, speakers, transcript_text

log = logging.getLogger(__name__)

SETTLE_TIME = timedelta(minutes=2)  # Teams needs a moment after the meeting ends to publish the transcript
TRANSCRIPT_SLACK = timedelta(minutes=10)  # transcripts can be created slightly before the start event


class TeamsPort(Protocol):
    """What the pipeline needs from Teams (TeamsAdapter in production, a fake in tests)."""

    async def meeting_info(self, teams_meeting_id: str) -> tuple[str | None, str | None, str | None]:
        """(Graph onlineMeeting id, organizer Entra id, title)."""
        ...

    async def chat_member_ids(self, chat_id: str) -> list[str]: ...

    async def send(self, conversation_id: str, activity: Any, *, service_url: str | None = None) -> Any: ...


class TeamsAdapter:
    def __init__(self, app: Any):
        self._app = app

    async def meeting_info(self, teams_meeting_id: str) -> tuple[str | None, str | None, str | None]:
        info = await self._app.api.meetings.get_by_id(teams_meeting_id)
        details, organizer = info.details, info.organizer
        return (
            details.ms_graph_resource_id if details else None,
            organizer.aad_object_id if organizer else None,
            details.title if details else None,
        )

    async def chat_member_ids(self, chat_id: str) -> list[str]:
        members = await self._app.api.conversations.members(chat_id).get_all()
        return [m.aad_object_id for m in members if getattr(m, "aad_object_id", None)]

    async def send(self, conversation_id: str, activity: Any, *, service_url: str | None = None) -> Any:
        return await self._app.send(conversation_id, activity, service_url=service_url)


@dataclass
class MomOutcome:
    status: Literal["posted", "not_ready", "error"]
    message: str = ""
    sent_to: int = 0


async def dm(teams: TeamsPort, aad_id: str, text: str) -> bool:
    person = repo.get_person(aad_id)
    if not person or not person.personal_conversation_id:
        return False
    conv = repo.get_conversation(person.personal_conversation_id)
    try:
        await teams.send(person.personal_conversation_id, text, service_url=conv.service_url if conv else None)
        return True
    except Exception:
        log.exception("DM to %s failed", aad_id)
        return False


async def recipients(meeting: Meeting, teams: TeamsPort, settings: Settings) -> list[str]:
    ids: list[str] = []
    if settings.mom_recipients == "attendees" and meeting.chat_id:
        try:
            ids += await teams.chat_member_ids(meeting.chat_id)
        except Exception:
            log.warning("Couldn't list members of meeting chat %s", meeting.chat_id, exc_info=True)
    ids += settings.admin_ids
    if meeting.requested_by_aad_id:
        ids.append(meeting.requested_by_aad_id)
    return list(dict.fromkeys(ids))


def _pick_transcript(transcripts: list[dict[str, Any]], meeting: Meeting) -> dict[str, Any] | None:
    def created(t: dict[str, Any]) -> datetime:
        raw = str(t.get("createdDateTime") or "1970-01-01T00:00:00Z").replace("Z", "+00:00")
        return datetime.fromisoformat(raw).replace(tzinfo=None)

    candidates = [t for t in transcripts if t.get("id") and not repo.transcript_used(t["id"], meeting.id)]
    if meeting.started_at:
        candidates = [t for t in candidates if created(t) >= meeting.started_at - TRANSCRIPT_SLACK]
    return max(candidates, key=created, default=None)


async def generate_mom(
    meeting: Meeting,
    *,
    teams: TeamsPort,
    graph: GraphClient,
    llm: LLM,
    settings: Settings,
    now: datetime | None = None,
) -> MomOutcome:
    now = now or utcnow()
    try:
        if not (meeting.online_meeting_id and meeting.organizer_aad_id):
            graph_id, organizer, title = await teams.meeting_info(meeting.teams_meeting_id or "")
            meeting = repo.update_meeting(
                meeting.id, online_meeting_id=graph_id, organizer_aad_id=organizer, subject=meeting.subject or title or ""
            )
        if not (meeting.online_meeting_id and meeting.organizer_aad_id):
            return MomOutcome("error", "Teams didn't tell me which online meeting this is.")
        transcript = _pick_transcript(
            await graph.list_transcripts(meeting.organizer_aad_id, meeting.online_meeting_id), meeting
        )
        if transcript is None:
            return MomOutcome("not_ready", "no transcript yet")
        vtt = await graph.transcript_vtt(meeting.organizer_aad_id, meeting.online_meeting_id, transcript["id"])
    except GraphError as e:
        if e.status in (401, 403):
            return MomOutcome(
                "error",
                "Microsoft Graph refused access to the transcript. The meeting organizer needs to approve my "
                "permissions when adding me to the meeting (remove and re-add the app if it was skipped).",
            )
        return MomOutcome("error", str(e))
    except Exception as e:
        log.exception("Fetching the transcript for meeting %s failed", meeting.id)
        return MomOutcome("error", f"Fetching the transcript failed: {e}")

    turns = parse_vtt(vtt)
    if not turns:
        return MomOutcome("not_ready", "the transcript is empty")

    ended = meeting.ended_at or now
    try:
        minutes = await write_minutes(
            llm,
            title=meeting.subject,
            ended_utc=ended,
            participants=speakers(turns),
            transcript=transcript_text(turns),
            tz=settings.tz,
            eod=settings.eod_time,
        )
    except LLMError as e:
        return MomOutcome("error", f"Claude couldn't write the minutes: {e}")

    track_action_items(
        minutes,
        chat_id=meeting.chat_id,
        meeting_ref=f"meeting:{meeting.id}",
        created_by=meeting.requested_by_aad_id or meeting.organizer_aad_id,
    )
    text = render_mom(meeting.subject, ended, minutes, settings.tz)
    repo.update_meeting(meeting.id, transcript_id=transcript["id"], mom_text=text, mom_posted_at=now)

    sent = 0
    for aad in await recipients(meeting, teams, settings):
        sent += await dm(teams, aad, text)
    log.info("MOM for meeting %s %r sent to %d people", meeting.id, meeting.subject, sent)
    return MomOutcome("posted", sent_to=sent)


async def mom_sweep(
    *, teams: TeamsPort, graph: GraphClient, llm: LLM, settings: Settings, now: datetime | None = None
) -> int:
    """Try every ended meeting still waiting for minutes; give up after MOM_GIVE_UP_HOURS. Returns MOMs posted."""
    now = now or utcnow()
    posted = 0
    for meeting in repo.meetings_awaiting_mom():
        if now - meeting.ended_at < SETTLE_TIME:
            continue
        outcome = await generate_mom(meeting, teams=teams, graph=graph, llm=llm, settings=settings, now=now)
        if outcome.status == "posted":
            posted += 1
            continue
        if outcome.status == "error":
            log.warning("MOM for meeting %s: %s", meeting.id, outcome.message)
        if now - meeting.ended_at >= timedelta(hours=settings.mom_give_up_hours):
            repo.update_meeting(meeting.id, gave_up_at=now)
            reason = outcome.message if outcome.status == "error" else "no transcript appeared"
            text = (
                f"⚠️ I couldn't write the minutes for **{meeting.subject or 'a meeting'}**: {reason}. "
                "Transcription has to be turned on during the meeting."
            )
            for aad in dict.fromkeys([meeting.requested_by_aad_id, *settings.admin_ids]):
                if aad:
                    await dm(teams, aad, text)
    return posted
