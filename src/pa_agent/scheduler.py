"""Scheduled jobs (APScheduler, in the bot's own event loop)."""

from __future__ import annotations

import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from .calls.reminders import call_reminder_sweep
from .config import Settings
from .eta.followup import Messenger, eod_sweep

log = logging.getLogger(__name__)


def build_scheduler(app: Messenger, settings: Settings) -> AsyncIOScheduler:
    """Create (but don't start) the scheduler with the EOD sweep at EOD_TIME on WORKDAYS, local time."""
    scheduler = AsyncIOScheduler(timezone=settings.tz)
    scheduler.add_job(
        eod_sweep,
        CronTrigger(
            day_of_week=settings.workdays,
            hour=settings.eod_time.hour,
            minute=settings.eod_time.minute,
            timezone=settings.tz,
        ),
        args=[app, settings],
        id="eod-sweep",
        name="EOD follow-ups",
        replace_existing=True,
        coalesce=True,
        misfire_grace_time=3600,  # still run if the bot was briefly down at EOD
    )
    # Cheap DB check each minute; reminders fire inside each call's [start - N min, start) window.
    scheduler.add_job(
        call_reminder_sweep,
        IntervalTrigger(minutes=1, timezone=settings.tz),
        args=[app, settings],
        id="call-reminders",
        name="Client-call reminders",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
    )
    return scheduler
