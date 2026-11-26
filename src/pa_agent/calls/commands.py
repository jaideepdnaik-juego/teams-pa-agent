"""addcall / calls / removecall: register weekly client calls. Functions return reply text."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import time

from microsoft_teams.api import Account, MessageActivity

from ..bot.activity import base_conversation_id
from ..bot.people import PersonRef, resolve_person
from ..config import Settings
from ..db import ClientCall, repo

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_DAY_ALIASES = {
    "mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4, "sat": 5, "sun": 6,
    **{d.lower(): i for i, d in enumerate(WEEKDAYS)},
}

ADDCALL_USAGE = (
    "To add a weekly client call: **addcall <name> every <day> <time> with @people**, e.g. "
    "_addcall Acme weekly sync every Tuesday 4pm with @Ravi @Priya_. "
    "Run it in the project's channel or chat so the reminder lists that chat's open tasks."
)

_ADDCALL = re.compile(
    r"^addcall:?\s+(?P<name>.+?)\s+every\s+(?P<day>[a-z]+)\s+(?:at\s+)?"
    r"(?P<time>\d{1,2}(?:[:.]\d{2})?\s*(?:am|pm)?)(?:\s+with\s+(?P<with>.+?))?[.!]?$",
    re.IGNORECASE,
)


def parse_clock(text: str) -> time | None:
    """'4pm', '4:30 PM', '16:00', '9.30am'. A bare 1-7 means PM (nobody has a client call at 4 am)."""
    m = re.fullmatch(r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?", text.strip().lower())
    if not m:
        return None
    hour, minute, ampm = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if minute > 59:
        return None
    if ampm:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if ampm == "pm" else 0)
    elif 1 <= hour <= 7:
        hour += 12
    return time(hour, minute) if hour <= 23 else None


def fmt_clock(t: time) -> str:
    return t.strftime("%I:%M %p").lstrip("0")


@dataclass(frozen=True)
class CallSpec:
    name: str
    weekday: int
    start_time: time
    with_text: str


def parse_addcall(text: str) -> CallSpec | None:
    m = _ADDCALL.match(" ".join(text.split()))
    if not m:
        return None
    weekday = _DAY_ALIASES.get(m.group("day").lower())
    start = parse_clock(m.group("time"))
    name = m.group("name").strip(" :-\"'")
    if weekday is None or start is None or not name:
        return None
    return CallSpec(name[:120], weekday, start, (m.group("with") or "").strip())


def _attendees(spec: CallSpec, speaker: Account, mentioned: list[Account]) -> tuple[list[PersonRef], list[str]]:
    """People to remind besides the creator, plus error messages for names we couldn't resolve."""
    if mentioned:
        names = [a.name or "" for a in mentioned]
    else:
        names = [n for n in re.split(r",|\band\b|&", spec.with_text) if n.strip()]
    people, errors = [], []
    for name in names:
        ref = resolve_person(name, speaker, mentioned)
        (errors if isinstance(ref, str) else people).append(ref)
    return people, errors


def add_call(text: str, activity: MessageActivity, mentioned: list[Account], settings: Settings) -> str:
    spec = parse_addcall(text)
    if spec is None:
        return ADDCALL_USAGE
    speaker = activity.from_
    if not speaker.aad_object_id:
        return "I couldn't tell who you are. Try again from Teams."
    people, errors = _attendees(spec, speaker, mentioned)
    if errors:
        return "\n\n".join(errors)

    shared = (activity.conversation.conversation_type or "personal") != "personal"
    call = repo.add_call(
        ClientCall(
            name=spec.name,
            conversation_id=base_conversation_id(activity.conversation.id) if shared else "",
            weekday=spec.weekday,
            start_time=spec.start_time,
            remind_minutes_before=settings.call_remind_minutes,
            created_by_aad_id=speaker.aad_object_id,
            attendee_aad_ids=",".join(p.aad_id for p in people),
        )
    )

    names = ["you"] + [p.name for p in people if p.aad_id != speaker.aad_object_id]
    who = names[0] if len(names) == 1 else ", ".join(names[:-1]) + f" and {names[-1]}"
    scope = "open items from this chat" if shared else "their open tasks"
    lines = [
        f"📞 Added call **#{call.id} {call.name}**: every {WEEKDAYS[call.weekday]} at {fmt_clock(call.start_time)}. "
        f"I'll DM {who} {call.remind_minutes_before} min before, with {scope}."
    ]
    unreachable = [
        "you" if aad == speaker.aad_object_id else (p.name if (p := repo.get_person(aad)) else aad)
        for aad in call.recipients
        if not can_dm(aad)
    ]
    if unreachable:
        lines.append(
            f"⚠️ I can't DM {', '.join(unreachable)} yet: reminders only reach people who have sent me "
            "**hi** in a 1:1 chat once."
        )
    return "\n\n".join(lines)


def can_dm(aad_id: str) -> bool:
    person = repo.get_person(aad_id)
    return bool(person and person.personal_conversation_id)


def list_calls(settings: Settings) -> str:
    calls = repo.active_calls()
    if not calls:
        return "No client calls set up yet. " + ADDCALL_USAGE
    lines = []
    for c in calls:
        names = [p.name for i in c.recipients if (p := repo.get_person(i))]
        conv = repo.get_conversation(c.conversation_id) if c.conversation_id else None
        where = f" · tasks from {conv.name}" if conv and conv.name else ""
        lines.append(
            f"- **#{c.id} {c.name}**: {WEEKDAYS[c.weekday]} {fmt_clock(c.start_time)} · "
            f"reminds {', '.join(names) or 'nobody'}{where}"
        )
    return f"**Client calls ({len(calls)})**\n\n" + "\n".join(lines) + "\n\nRemove one with **removecall <id>**."


def remove_call(args: str, user_aad_id: str | None, settings: Settings) -> str:
    m = re.match(r"^\s*#?\s*(\d+)\b", args or "")
    if not m:
        return "Tell me which call: **removecall <id>**. Send **calls** to see the ids."
    call = repo.get_call(int(m.group(1)))
    if call is None or not call.active:
        return f"I can't find call #{m.group(1)}."
    if user_aad_id not in (call.created_by_aad_id, *settings.admin_ids):
        return f"Only whoever added call #{call.id} (or an admin) can remove it."
    repo.deactivate_call(call.id)
    return f"🗑️ Removed call #{call.id} **{call.name}**."
