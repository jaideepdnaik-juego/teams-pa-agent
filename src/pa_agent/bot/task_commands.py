"""Task commands from chat (done, cancel, reschedule, mytasks, tasks @someone). Functions return reply text."""

from __future__ import annotations

import re
from datetime import datetime

from ..config import Settings
from ..db import Task, TaskStatus, repo
from ..db.models import utcnow
from ..eta.extract import resolve_when
from ..llm import LLM
from ..timeutil import fmt_local

# The whole message must be a done-marker, so "done with lunch" doesn't close anything.
_DONE = re.compile(
    r"^\s*(?:it['’]?s\s+|all\s+)?(?:done|completed|finished|closed)\s*(?:#?\s*(\d+))?\s*[.!✅\U0001F44D\s]*$",
    re.IGNORECASE,
)


def parse_done(text: str | None) -> tuple[bool, int | None]:
    """('done' marker?, task id if one was given)."""
    m = _DONE.match(text or "")
    if not m:
        return False, None
    return True, int(m.group(1)) if m.group(1) else None


def _line(t: Task, settings: Settings, now: datetime) -> str:
    if t.due_at is None:
        due = "no ETA"
    else:
        due = f"due {fmt_local(t.due_at, settings.tz, now)}" + (" ⚠️ overdue" if t.due_at < now else "")
    return f"- **#{t.id}** {t.title}: {due}"


def _check_editable(task: Task | None, task_id: int, user_aad_id: str | None, settings: Settings, verb: str) -> str | None:
    """Error message if `user` may not change `task` (owner, creator and admins may), else None."""
    if task is None:
        return f"I can't find task #{task_id}."
    allowed = user_aad_id and (
        user_aad_id in (task.owner_aad_id, task.created_by_aad_id) or user_aad_id in settings.admin_ids
    )
    if not allowed:
        return f"Task #{task.id} belongs to {task.owner_name or 'someone else'}. Only they (or an admin) can {verb} it."
    if task.status != TaskStatus.OPEN:
        return f"Task #{task.id} is already {task.status.value}."
    return None


def _close(task: Task, user_aad_id: str | None, settings: Settings) -> str:
    if err := _check_editable(task, task.id, user_aad_id, settings, "close"):
        return err
    repo.set_task_status(task.id, TaskStatus.DONE)
    return f"✅ Closed #{task.id}: **{task.title}**. Nice work!"


def complete_by_id(task_id: int, user_aad_id: str | None, settings: Settings) -> str:
    task = repo.get_task(task_id)
    if task is None:
        return f"I can't find task #{task_id}."
    return _close(task, user_aad_id, settings)


def parse_task_id(args: str) -> int | None:
    m = re.match(r"^\s*#?\s*(\d+)\b", args or "")
    return int(m.group(1)) if m else None


def cancel_by_id(args: str, user_aad_id: str | None, settings: Settings) -> str:
    task_id = parse_task_id(args)
    if task_id is None:
        return "Tell me which task: **cancel <id>**. Send **mytasks** to see the ids."
    task = repo.get_task(task_id)
    if err := _check_editable(task, task_id, user_aad_id, settings, "cancel"):
        return err
    repo.set_task_status(task_id, TaskStatus.CANCELLED)
    return f"🗑️ Cancelled #{task_id}: **{task.title}**."


RESCHEDULE_USAGE = "Use **reschedule <id> <when>**, e.g. _reschedule 12 Monday noon_."


async def reschedule(
    args: str, user_aad_id: str | None, llm: LLM | None, settings: Settings, now: datetime | None = None
) -> str:
    m = re.match(r"^\s*#?\s*(\d+)\s+(?:to\s+|by\s+|for\s+)?(.+?)\s*$", args or "")
    if not m:
        return RESCHEDULE_USAGE
    task_id, when = int(m.group(1)), m.group(2)
    task = repo.get_task(task_id)
    if err := _check_editable(task, task_id, user_aad_id, settings, "reschedule"):
        return err
    if llm is None:
        return "Claude isn't configured, so I can't read deadlines."
    now = now or utcnow()
    due = await resolve_when(llm, when, sent_at_utc=now, tz=settings.tz, eod=settings.eod_time)
    if due is None:
        return f"I couldn't work out the deadline \"{when}\". {RESCHEDULE_USAGE}"
    repo.update_task_due(task_id, due)
    return f"🗓️ Moved #{task_id} **{task.title}** to {fmt_local(due, settings.tz, now)}."


def complete_in_context(
    user_aad_id: str | None,
    settings: Settings,
    *,
    conversation_id: str | None = None,
    thread_id: str | None = None,
    now: datetime | None = None,
) -> str | None:
    """Close the user's only open task in this conversation/thread (or overall, if no conversation given).

    Returns None when there is nothing to close, so callers can stay silent for unaddressed messages.
    """
    if not user_aad_id:
        return None
    tasks = repo.open_tasks_for(user_aad_id)
    if conversation_id is not None:
        tasks = [t for t in tasks if t.conversation_id == conversation_id]
        if thread_id is not None:
            tasks = [t for t in tasks if t.thread_id == thread_id]
    if not tasks:
        return None
    if len(tasks) == 1:
        return _close(tasks[0], user_aad_id, settings)
    now = now or utcnow()
    lines = "\n".join(_line(t, settings, now) for t in tasks)
    return f"You have {len(tasks)} open tasks here. Which one is done?\n\n{lines}\n\nReply **done <id>**."


def my_tasks_text(user_aad_id: str | None, settings: Settings, now: datetime | None = None) -> str:
    tasks = repo.open_tasks_for(user_aad_id) if user_aad_id else []
    if not tasks:
        return "You have no open tasks. 🎉"
    now = now or utcnow()
    lines = "\n".join(_line(t, settings, now) for t in tasks)
    return f"**Your open tasks ({len(tasks)})**\n\n{lines}\n\nReply **done <id>** when one is finished."


def tasks_of_text(aad_id: str, name: str, settings: Settings, now: datetime | None = None) -> str:
    tasks = repo.open_tasks_for(aad_id)
    if not tasks:
        return f"{name} has no open tasks."
    now = now or utcnow()
    lines = "\n".join(_line(t, settings, now) for t in tasks)
    return f"**{name}'s open tasks ({len(tasks)})**\n\n{lines}"
