"""Before each weekly client call, DM the attendees a short brief of open items."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from ..config import Settings
from ..db import ClientCall, Task, TaskStatus, repo
from ..db.models import utcnow
from ..eta.followup import Messenger
from ..timeutil import fmt_local, to_local, to_naive_utc
from .commands import fmt_clock

log = logging.getLogger(__name__)

MAX_ITEMS = 15
FIRST_LOOKBACK = timedelta(days=7)  # "closed since last call" window for a call's first reminder


def reminder_window(call: ClientCall, now_utc: datetime, settings: Settings) -> tuple[datetime, datetime] | None:
    """(remind_at, start) in naive UTC if today is the call's day, else None."""
    local = to_local(now_utc, settings.tz)
    if local.weekday() != call.weekday:
        return None
    start = to_naive_utc(datetime.combine(local.date(), call.start_time), settings.tz)
    return start - timedelta(minutes=call.remind_minutes_before), start


def is_due(call: ClientCall, now_utc: datetime, settings: Settings) -> bool:
    """Inside [remind_at, start) and not reminded yet today. Catches up after a restart within the window."""
    window = reminder_window(call, now_utc, settings)
    if window is None or not window[0] <= now_utc < window[1]:
        return False
    if call.last_reminded_at is None:
        return True
    return to_local(call.last_reminded_at, settings.tz).date() != to_local(now_utc, settings.tz).date()


def _scope_tasks(call: ClientCall) -> list[Task]:
    if call.conversation_id:
        return repo.open_tasks_in_conversation(call.conversation_id)
    return repo.open_tasks_for_owners(call.recipients)


def _closed_since(call: ClientCall, since: datetime) -> list[Task]:
    owners = set(call.recipients)
    return [
        t
        for t in repo.tasks_completed_since(since)
        if t.status == TaskStatus.DONE
        and (t.conversation_id == call.conversation_id if call.conversation_id else t.owner_aad_id in owners)
    ]


def _line(t: Task, settings: Settings, now: datetime) -> str:
    owner = f" ({t.owner_name})" if t.owner_name else ""
    if t.due_at is None:
        return f"- **#{t.id}** {t.title}{owner}"
    flag = " ⚠️ overdue" if t.due_at < now else ""
    return f"- **#{t.id}** {t.title}{owner}: due {fmt_local(t.due_at, settings.tz, now)}{flag}"


def brief_text(call: ClientCall, now: datetime, settings: Settings) -> str:
    window = reminder_window(call, now, settings)
    minutes = max(0, round((window[1] - now).total_seconds() / 60)) if window else call.remind_minutes_before
    parts = [f"📞 **{call.name}** at {fmt_clock(call.start_time)} (in {minutes} min)"]

    open_tasks = _scope_tasks(call)
    if open_tasks:
        shown = "\n".join(_line(t, settings, now) for t in open_tasks[:MAX_ITEMS])
        more = f"\n- …and {len(open_tasks) - MAX_ITEMS} more" if len(open_tasks) > MAX_ITEMS else ""
        parts.append(f"**Open items ({len(open_tasks)})**\n\n{shown}{more}")
    else:
        parts.append("No open items. 🎉")

    closed = _closed_since(call, call.last_reminded_at or now - FIRST_LOOKBACK)
    if closed:
        parts.append(
            f"**Closed since last call ({len(closed)})**\n\n"
            + "\n".join(f"- **#{t.id}** {t.title}" for t in closed[:MAX_ITEMS])
        )
    return "\n\n".join(parts)


async def call_reminder_sweep(app: Messenger, settings: Settings, now_utc: datetime | None = None) -> int:
    """Send any reminders that are due. Runs every minute; returns the number of DMs sent."""
    now = now_utc or utcnow()
    sent = 0
    for call in repo.active_calls():
        if not is_due(call, now, settings):
            continue
        text = brief_text(call, now, settings)
        for aad in call.recipients:
            person = repo.get_person(aad)
            if not person or not person.personal_conversation_id:
                log.warning("Call #%s: can't DM %s (never messaged the bot 1:1)", call.id, aad)
                continue
            conv = repo.get_conversation(person.personal_conversation_id)
            try:
                await app.send(person.personal_conversation_id, text, service_url=conv.service_url if conv else None)
                sent += 1
            except Exception:
                log.exception("Call #%s: reminder DM to %s failed", call.id, aad)
        repo.mark_call_reminded(call.id, now)  # even if nobody was reachable: don't retry every minute
        log.info("Call reminder #%s %r sent to %d people", call.id, call.name, sent)
    return sent
