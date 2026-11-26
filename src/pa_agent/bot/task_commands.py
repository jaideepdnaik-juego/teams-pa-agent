"""'done' and 'mytasks': closing and listing tasks from chat. Functions return the reply text."""

from __future__ import annotations

import re
from datetime import datetime

from ..config import Settings
from ..db import Task, TaskStatus, repo
from ..db.models import utcnow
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


def _close(task: Task, user_aad_id: str | None, settings: Settings) -> str:
    allowed = user_aad_id and (
        user_aad_id in (task.owner_aad_id, task.created_by_aad_id) or user_aad_id in settings.admin_ids
    )
    if not allowed:
        return f"Task #{task.id} belongs to {task.owner_name or 'someone else'}. Only they (or an admin) can close it."
    if task.status != TaskStatus.OPEN:
        return f"Task #{task.id} is already {task.status.value}."
    repo.set_task_status(task.id, TaskStatus.DONE)
    return f"✅ Closed #{task.id}: **{task.title}**. Nice work!"


def complete_by_id(task_id: int, user_aad_id: str | None, settings: Settings) -> str:
    task = repo.get_task(task_id)
    if task is None:
        return f"I can't find task #{task_id}."
    return _close(task, user_aad_id, settings)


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
