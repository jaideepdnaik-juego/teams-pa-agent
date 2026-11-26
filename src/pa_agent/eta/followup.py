"""End-of-day sweep: nudge owners of overdue tasks and send the admins a summary."""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, time
from typing import Any, Protocol

from microsoft_teams.api import Account, MessageActivityInput

from ..config import Settings
from ..db import Task, repo
from ..db.models import utcnow
from ..timeutil import fmt_local, to_local, to_naive_utc

log = logging.getLogger(__name__)


class Messenger(Protocol):
    """The parts of microsoft_teams.apps.App the sweep uses (so tests can pass a fake)."""

    async def send(self, conversation_id: str, activity: Any, *, service_url: str | None = None) -> Any: ...

    async def reply(
        self, conversation_id: str, message_id: str, activity: Any, *, service_url: str | None = None
    ) -> Any: ...


@dataclass
class SweepReport:
    overdue: int = 0
    nudged_dm: int = 0
    nudged_in_chat: int = 0
    skipped_already_nudged_today: int = 0
    failed: int = 0
    admins_notified: int = 0
    admins_unreachable: list[str] = field(default_factory=list)

    def __str__(self) -> str:
        return (
            f"{self.overdue} overdue, {self.nudged_dm} nudged by DM, {self.nudged_in_chat} in chat, "
            f"{self.skipped_already_nudged_today} already nudged today, {self.failed} failed, "
            f"{self.admins_notified} admin summaries sent"
        )


def _service_url(conversation_id: str) -> str | None:
    conv = repo.get_conversation(conversation_id)
    return conv.service_url if conv else None


def _task_line(t: Task, settings: Settings, now: datetime, with_owner: bool = False) -> str:
    owner = f" ({t.owner_name or 'no owner'})" if with_owner else ""
    due = fmt_local(t.due_at, settings.tz, now) if t.due_at else "no ETA"
    nudges = f", nudged {t.followups_sent}×" if with_owner and t.followups_sent else ""
    return f"- **#{t.id}** {t.title}{owner}: due {due}{nudges}"


def dm_text(name: str, tasks: list[Task], settings: Settings, now: datetime) -> str:
    first = (name or "there").split(" ")[0]
    lines = "\n".join(_task_line(t, settings, now) for t in tasks)
    noun = "this is" if len(tasks) == 1 else "these are"
    return (
        f"⏰ Hi {first}, {noun} past the ETA:\n\n{lines}\n\n"
        "Reply **done <id>** when finished, or **reschedule <id> <when>** if the ETA changed."
    )


def in_chat_activity(tasks: list[Task], settings: Settings, now: datetime) -> MessageActivityInput:
    """One message per conversation/thread, @mentioning each owner we can mention."""
    msg = MessageActivityInput(text="⏰ ")
    by_owner: dict[tuple[str | None, str], list[Task]] = defaultdict(list)
    for t in tasks:
        by_owner[(t.owner_aad_id, t.owner_name)].append(t)
    first = True
    for (aad, name), owned in by_owner.items():
        if not first:
            msg.add_text("\n\n")
        first = False
        person = repo.get_person(aad) if aad else None
        if person and person.teams_id:
            msg.add_mention(Account(id=person.teams_id, name=person.name or name))
        else:
            msg.add_text(f"**{name or 'Someone'}**")
        msg.add_text(", past the ETA:\n\n" + "\n".join(_task_line(t, settings, now) for t in owned))
    msg.add_text("\n\nReply **done** here when finished, or **reschedule <id> <when>** if the ETA changed.")
    return msg


def admin_summary(overdue: list[Task], closed_today: int, open_later: int, settings: Settings, now: datetime) -> str:
    day = to_local(now, settings.tz)
    head = f"📋 **EOD summary**: {day:%a} {day.day} {day:%b}\n\n"
    if overdue:
        body = f"**Overdue ({len(overdue)})**\n\n" + "\n".join(
            _task_line(t, settings, now, with_owner=True) for t in overdue
        )
    else:
        body = "Nothing overdue 🎉"
    return f"{head}{body}\n\n**Closed today:** {closed_today}  ·  **Open, due later:** {open_later}"


async def _post_in_source(app: Messenger, conv_id: str, thread_id: str | None, activity: Any) -> None:
    url = _service_url(conv_id)
    if thread_id:
        await app.reply(conv_id, thread_id, activity, service_url=url)
    else:
        await app.send(conv_id, activity, service_url=url)


async def eod_sweep(app: Messenger, settings: Settings, now_utc: datetime | None = None) -> SweepReport:
    now = now_utc or utcnow()
    today = to_local(now, settings.tz).date()
    report = SweepReport()

    overdue = repo.open_tasks_due_before(now)
    report.overdue = len(overdue)
    due_for_nudge: list[Task] = []
    for t in overdue:
        if t.last_followup_at and to_local(t.last_followup_at, settings.tz).date() == today:
            report.skipped_already_nudged_today += 1  # e.g. a manual "eod" run earlier today
        else:
            due_for_nudge.append(t)

    # 1. DM owners who have a 1:1 chat with the bot; everyone else is nudged where the ETA was given.
    by_owner: dict[str | None, list[Task]] = defaultdict(list)
    for t in due_for_nudge:
        by_owner[t.owner_aad_id].append(t)
    in_chat: list[Task] = []
    for aad, tasks in by_owner.items():
        person = repo.get_person(aad) if aad else None
        if person and person.personal_conversation_id:
            conv_id = person.personal_conversation_id
            try:
                await app.send(conv_id, dm_text(person.name, tasks, settings, now), service_url=_service_url(conv_id))
            except Exception:
                log.warning("DM to %s failed; falling back to the source conversation", aad, exc_info=True)
                in_chat.extend(tasks)
                continue
            for t in tasks:
                repo.record_followup(t.id, now)
            report.nudged_dm += len(tasks)
        else:
            in_chat.extend(tasks)

    by_place: dict[tuple[str, str | None], list[Task]] = defaultdict(list)
    for t in in_chat:
        if t.conversation_id:
            by_place[(t.conversation_id, t.thread_id)].append(t)
        else:
            report.failed += 1
    for (conv_id, thread_id), tasks in by_place.items():
        try:
            await _post_in_source(app, conv_id, thread_id, in_chat_activity(tasks, settings, now))
        except Exception:
            log.exception("Follow-up in %s failed", conv_id)
            report.failed += len(tasks)
            continue
        for t in tasks:
            repo.record_followup(t.id, now)
        report.nudged_in_chat += len(tasks)

    # 2. Summary for the admins (re-read so nudge counts are current).
    overdue = repo.open_tasks_due_before(now)
    start_of_day = to_naive_utc(datetime.combine(today, time.min), settings.tz)
    summary = admin_summary(
        overdue, len(repo.tasks_completed_since(start_of_day)), repo.count_open_due_after(now), settings, now
    )
    for admin in settings.admin_ids:
        person = repo.get_person(admin)
        if not person or not person.personal_conversation_id:
            report.admins_unreachable.append(admin)
            log.warning("Admin %s has never messaged the bot 1:1, so can't get the EOD summary", admin)
            continue
        try:
            conv_id = person.personal_conversation_id
            await app.send(conv_id, summary, service_url=_service_url(conv_id))
            report.admins_notified += 1
        except Exception:
            log.exception("EOD summary to admin %s failed", admin)
            report.admins_unreachable.append(admin)

    log.info("EOD sweep: %s", report)
    return report
