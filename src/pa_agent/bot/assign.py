"""'assign <what> to <who> [by <when>]': create a task for someone and let them know."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from microsoft_teams.api import Account, MessageActivity, MessageActivityInput

from ..config import Settings
from ..db import Task, TaskSource, repo
from ..db.models import utcnow
from ..eta.extract import resolve_when
from ..llm import LLM
from ..timeutil import aware_to_naive_utc, fmt_local
from .activity import base_conversation_id, thread_root
from .people import PersonRef, resolve_person

USAGE = (
    "To assign a task: **assign <what> to <who> by <when>**, e.g. "
    "_assign UI fixes to @Ravi by Friday_. The deadline is optional."
)

# The title is greedy, so "to" inside it is fine: the *last* " to " separates the assignee.
_ASSIGN = re.compile(
    r"^assign:?\s+(?P<title>.+)\s+to\s+(?P<who>.+?)(?:\s+(?:by|before|due|on|until|till)\s+(?P<when>.+?))?[.!]?$",
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True)
class AssignRequest:
    title: str
    who: str
    when: str | None


def parse_assign(text: str) -> AssignRequest | None:
    m = _ASSIGN.match(" ".join(text.split()))
    if not m:
        return None
    title = m.group("title").strip(" :-\"'")
    who = m.group("who").strip(" :,")
    if not title or not who:
        return None
    return AssignRequest(title=title[:200], who=who, when=(m.group("when") or "").strip() or None)


@dataclass
class AssignOutcome:
    reply: str | MessageActivityInput  # sent back where the command was given
    dm: tuple[str, str] | None = None  # (conversation_id, text) to notify the assignee privately
    task: Task | None = None


def _due_text(task: Task, settings: Settings, now: datetime) -> str:
    return f"due {fmt_local(task.due_at, settings.tz, now)}" if task.due_at else "no deadline"


async def assign_task(
    text: str,
    activity: MessageActivity,
    mentioned: list[Account],
    llm: LLM | None,
    settings: Settings,
) -> AssignOutcome:
    req = parse_assign(text)
    if req is None:
        return AssignOutcome(USAGE)

    speaker = activity.from_
    who = resolve_person(req.who, speaker, mentioned)
    if isinstance(who, str):
        return AssignOutcome(who)

    now = aware_to_naive_utc(activity.timestamp) or utcnow()
    due = None
    if req.when:
        if llm is None:
            return AssignOutcome("Claude isn't configured, so I can't read deadlines. Leave out the **by …** part.")
        due = await resolve_when(llm, req.when, sent_at_utc=now, tz=settings.tz, eod=settings.eod_time)
        if due is None:
            return AssignOutcome(f"I couldn't work out the deadline \"{req.when}\". Try e.g. _by Friday 5pm_.")

    shared = (activity.conversation.conversation_type or "personal") != "personal"
    task = repo.add_task(
        Task(
            title=req.title,
            owner_aad_id=who.aad_id,
            owner_name=who.name,
            created_by_aad_id=speaker.aad_object_id,
            # Only shared chats are useful for the EOD fallback @mention; a 1:1 with the assigner is not.
            conversation_id=base_conversation_id(activity.conversation.id) if shared else None,
            thread_id=thread_root(activity) if shared else None,
            source_message_id=activity.id,
            source=TaskSource.ASSIGNED,
            due_at=due,
        )
    )
    return notify_plan(task, who, speaker, shared, settings, now)


def notify_plan(
    task: Task, who: PersonRef, speaker: Account, shared: bool, settings: Settings, now: datetime
) -> AssignOutcome:
    due = _due_text(task, settings, now)
    done_hint = f"Reply **done {task.id}** when it's finished."

    if who.aad_id == speaker.aad_object_id:
        return AssignOutcome(f"📌 Added to your tasks: **{task.title}**, {due} (task #{task.id}).", task=task)

    person = repo.get_person(who.aad_id)
    if shared:
        # One message in the chat; the @mention notifies the assignee.
        msg = MessageActivityInput(text="📌 Assigned to ")
        if person and person.teams_id:
            msg.add_mention(Account(id=person.teams_id, name=person.name or who.name))
        else:
            msg.add_text(f"**{who.name}**")
        msg.add_text(f": **{task.title}**, {due} (task #{task.id}). {done_hint}")
        return AssignOutcome(msg, task=task)

    assigner = speaker.name or "Someone"
    if person and person.personal_conversation_id:
        dm = f"📋 {assigner} assigned you **{task.title}**, {due} (task #{task.id}). {done_hint}"
        return AssignOutcome(
            f"📌 Assigned to {who.name}: **{task.title}**, {due} (task #{task.id}). I've let them know.",
            dm=(person.personal_conversation_id, dm),
            task=task,
        )
    return AssignOutcome(
        f"📌 Assigned to {who.name}: **{task.title}**, {due} (task #{task.id}).\n\n"
        f"⚠️ {who.name} hasn't chatted with me yet, so I can't message them. Let them know, or assign it "
        "in a shared chat or channel where I can @mention them.",
        task=task,
    )
