"""Turn a chat message into a tracked Task when it contains a commitment."""

from __future__ import annotations

import logging
from datetime import datetime

from microsoft_teams.api import Account, MessageActivity

from ..bot.activity import base_conversation_id, mentioned_accounts, plain_text, thread_root
from ..config import Settings
from ..db import Task, TaskSource, repo
from ..db.models import utcnow
from ..llm import LLM
from ..timeutil import aware_to_naive_utc, fmt_local
from .extract import extract_commitment

log = logging.getLogger(__name__)


def resolve_owner(owner: str, speaker: Account, mentioned: list[Account]) -> tuple[str | None, str]:
    """Map the extracted owner ("speaker" or a name) to (aad_id, display name).

    Order: the speaker; an @mentioned account whose name matches; a single known Person whose name matches.
    Falls back to (None, name) so the task is still tracked, just without a DM-able owner.
    """
    if owner == "speaker":
        return speaker.aad_object_id, speaker.name or ""
    needle = owner.lower().lstrip("@").strip()
    for acc in mentioned:
        name = (acc.name or "").lower()
        if needle and (needle in name or name.split(" ")[0] == needle.split(" ")[0]):
            aad = acc.aad_object_id
            if not aad and (p := repo.get_person_by_teams_id(acc.id)):
                aad = p.aad_id
            return aad, acc.name or owner
    people = repo.find_people_by_name(needle)
    if len(people) == 1:
        return people[0].aad_id, people[0].name
    return None, owner


async def capture_eta(activity: MessageActivity, llm: LLM, settings: Settings) -> Task | None:
    """Extract and store a commitment from `activity`. Returns the new Task, or None."""
    if not settings.eta_capture or not activity.id:
        return None
    conv_id = base_conversation_id(activity.conversation.id)
    conv = repo.get_conversation(conv_id)
    if conv is not None and not conv.track_etas:
        return None
    speaker = activity.from_
    sent_at = aware_to_naive_utc(activity.timestamp) or utcnow()

    commitment = await extract_commitment(
        llm,
        plain_text(activity),
        speaker=speaker.name or "",
        sent_at_utc=sent_at,
        tz=settings.tz,
        eod=settings.eod_time,
        min_confidence=settings.eta_min_confidence,
    )
    if commitment is None:
        return None
    if repo.find_task_by_source(conv_id, activity.id):  # Teams redelivered the same message
        return None

    owner_aad, owner_name = resolve_owner(commitment.owner, speaker, mentioned_accounts(activity))
    task = repo.add_task(
        Task(
            title=commitment.title,
            owner_aad_id=owner_aad,
            owner_name=owner_name,
            created_by_aad_id=speaker.aad_object_id,
            conversation_id=conv_id,
            thread_id=thread_root(activity),
            source_message_id=activity.id,
            source=TaskSource.CHAT,
            due_at=commitment.due_at,
        )
    )
    log.info("Captured ETA task #%s %r for %s due %s", task.id, task.title, owner_name, task.due_at)
    return task


def ack_text(task: Task, speaker_aad_id: str | None, settings: Settings, now_utc: datetime | None = None) -> str:
    due = fmt_local(task.due_at, settings.tz, now_utc or utcnow()) if task.due_at else "no ETA"
    who = "" if task.owner_aad_id and task.owner_aad_id == speaker_aad_id else f" for {task.owner_name}"
    return f"📌 Noted{who}: **{task.title}** by {due} (task #{task.id}). Reply **done** when it's finished."
