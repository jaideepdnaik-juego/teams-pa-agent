"""Keep Meeting rows in step with Teams meeting events and 'mom' requests.

A recurring meeting reuses the same chat (and often the same Teams meeting id), so a start/end after a
finished occurrence opens a new row instead of overwriting the old minutes.
"""

from __future__ import annotations

from datetime import datetime

from microsoft_teams.api import MessageActivity

from ..bot.activity import base_conversation_id
from ..db import Meeting, repo

NOT_A_MEETING_CHAT = (
    "Run **mom** in the meeting's own chat (open the meeting → Chat → _@PA Agent mom_), after the meeting, "
    "with transcription turned on."
)


def _finished(m: Meeting) -> bool:
    return bool(m.mom_posted_at or m.gave_up_at)


def record_meeting_start(teams_meeting_id: str, chat_id: str, title: str, start_utc: datetime) -> Meeting:
    m = repo.latest_meeting(teams_meeting_id)
    if m is None or _finished(m) or m.ended_at:
        return repo.add_meeting(
            Meeting(teams_meeting_id=teams_meeting_id, chat_id=chat_id, subject=title, started_at=start_utc)
        )
    return repo.update_meeting(m.id, started_at=start_utc, chat_id=chat_id, subject=title or m.subject)


def record_meeting_end(teams_meeting_id: str, chat_id: str, title: str, end_utc: datetime) -> Meeting:
    m = repo.latest_meeting(teams_meeting_id)
    if m is None or _finished(m):
        return repo.add_meeting(
            Meeting(teams_meeting_id=teams_meeting_id, chat_id=chat_id, subject=title, ended_at=end_utc)
        )
    return repo.update_meeting(m.id, ended_at=end_utc, chat_id=chat_id, subject=m.subject or title)


def request_mom(activity: MessageActivity, now_utc: datetime) -> Meeting | str:
    """The Meeting a 'mom' command in a meeting chat refers to (created if unseen), or an error message.

    A Meeting that already has minutes is returned as is, so the caller can resend them.
    """
    cd = activity.channel_data
    meeting_info = getattr(cd, "meeting", None) if cd else None
    teams_meeting_id = getattr(meeting_info, "id", None)
    if not teams_meeting_id:
        return NOT_A_MEETING_CHAT
    chat_id = base_conversation_id(activity.conversation.id)
    requester = activity.from_.aad_object_id
    m = repo.latest_meeting(teams_meeting_id)
    if m is not None and m.mom_posted_at:
        return m
    if m is None or m.gave_up_at:
        return repo.add_meeting(
            Meeting(teams_meeting_id=teams_meeting_id, chat_id=chat_id, ended_at=now_utc, requested_by_aad_id=requester)
        )
    return repo.update_meeting(m.id, requested_by_aad_id=requester, ended_at=m.ended_at or now_utc)
