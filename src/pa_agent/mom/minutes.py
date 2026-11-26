"""Write Minutes of Meeting from a transcript with the smart model, and turn action items into tasks."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from microsoft_teams.api import Account

from ..bot.people import resolve_person
from ..db import Task, TaskSource, repo
from ..eta.extract import DUE_RULES, check_due
from ..llm import LLM
from ..timeutil import fmt_local, to_local

SYSTEM = (
    "You write concise, accurate Minutes of Meeting for a game-development studio's project team. "
    "Answer only with JSON matching the schema."
)

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "decisions": {"type": "array", "items": {"type": "string"}},
        "action_items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "task": {"type": "string"},
                    "owner": {"type": ["string", "null"]},
                    "due_at_local_iso": {"type": ["string", "null"]},
                },
                "required": ["task", "owner", "due_at_local_iso"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["summary", "decisions", "action_items"],
    "additionalProperties": False,
}


def build_prompt(title: str, ended_local: datetime, participants: list[str], transcript: str, eod: time) -> str:
    return (
        f"Meeting: {title or 'Untitled meeting'}\n"
        f"Ended: {ended_local:%A %Y-%m-%d %H:%M} ({ended_local.tzinfo})\n"
        f"End of working day (EOD): {eod:%H:%M}\n"
        f"Participants: {', '.join(participants) or 'unknown'}\n\n"
        f'Transcript:\n"""\n{transcript}\n"""\n\n'
        "Write the minutes:\n"
        "- summary: 3-6 plain sentences on what was discussed and where things stand.\n"
        "- decisions: each concrete decision or agreement, one short sentence each. [] if none.\n"
        "- action_items: each concrete follow-up someone took on or was given. task: imperative, at most "
        "10 words. owner: that person's name as it appears in the participants list (or as spoken), null "
        f"if nobody took it. due_at_local_iso: {DUE_RULES} Resolve against the meeting end time. null if "
        "no deadline was mentioned.\n"
        "Only include what was actually said. Do not invent owners, dates or decisions."
    )


@dataclass
class ActionItem:
    task: str
    owner: str | None
    due_at: datetime | None  # naive UTC
    task_id: int | None = None  # set once tracked as a Task
    owner_name: str = ""


@dataclass
class Minutes:
    summary: str
    decisions: list[str] = field(default_factory=list)
    action_items: list[ActionItem] = field(default_factory=list)


def interpret_minutes(data: dict[str, Any], ended_utc: datetime, tz: ZoneInfo) -> Minutes:
    def clean(x: Any) -> str:
        return " ".join(str(x or "").split())

    items = []
    for raw in data.get("action_items") or []:
        if not isinstance(raw, dict) or not clean(raw.get("task")):
            continue
        owner = clean(raw.get("owner")) or None
        items.append(
            ActionItem(
                task=clean(raw["task"])[:200],
                owner=owner,
                due_at=check_due(raw.get("due_at_local_iso"), ended_utc, tz),
                owner_name=owner or "",
            )
        )
    return Minutes(
        summary=str(data.get("summary") or "").strip(),
        decisions=[d for d in (clean(x) for x in data.get("decisions") or []) if d],
        action_items=items,
    )


async def write_minutes(
    llm: LLM, *, title: str, ended_utc: datetime, participants: list[str], transcript: str, tz: ZoneInfo, eod: time
) -> Minutes:
    prompt = build_prompt(title, to_local(ended_utc, tz), participants, transcript, eod)
    data = await llm.extract(prompt, SCHEMA, system=SYSTEM, tier="smart")
    return interpret_minutes(data, ended_utc, tz)


_NOBODY = Account(id="", name="")


def track_action_items(minutes: Minutes, *, chat_id: str | None, meeting_ref: str, created_by: str | None) -> int:
    """Create a Task for every action item whose owner is a known person. Returns how many were created."""
    created = 0
    for item in minutes.action_items:
        if not item.owner:
            continue
        who = resolve_person(item.owner, _NOBODY, [])
        if isinstance(who, str):
            continue  # unknown or ambiguous (e.g. someone from the client side): listed in the MOM only
        task = repo.add_task(
            Task(
                title=item.task,
                owner_aad_id=who.aad_id,
                owner_name=who.name,
                created_by_aad_id=created_by,
                conversation_id=chat_id,
                source_message_id=meeting_ref,
                source=TaskSource.MOM,
                due_at=item.due_at,
            )
        )
        item.task_id, item.owner_name = task.id, who.name
        created += 1
    return created


def render_mom(title: str, ended_utc: datetime, minutes: Minutes, tz: ZoneInfo) -> str:
    day = to_local(ended_utc, tz)
    parts = [f"📝 **MOM: {title or 'Meeting'}** ({day:%a} {day.day} {day:%b})", f"**Summary**\n\n{minutes.summary}"]
    if minutes.decisions:
        parts.append("**Decisions**\n\n" + "\n".join(f"- {d}" for d in minutes.decisions))
    if minutes.action_items:
        lines = []
        for a in minutes.action_items:
            ref = f"**#{a.task_id}** " if a.task_id else ""
            owner = f" ({a.owner_name})" if a.owner_name else " (no owner)"
            due = f": due {fmt_local(a.due_at, tz, ended_utc)}" if a.due_at else ""
            lines.append(f"- {ref}{a.task}{owner}{due}")
        parts.append("**Action items**\n\n" + "\n".join(lines))
        if any(a.task_id for a in minutes.action_items):
            parts.append("_Numbered items are tracked: owners get EOD reminders until they reply **done <id>**._")
    else:
        parts.append("**Action items**\n\nNone recorded.")
    return "\n\n".join(parts)
