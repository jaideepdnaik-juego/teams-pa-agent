"""Scheduled jobs (APScheduler, in the bot's own event loop)."""

from __future__ import annotations

import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from .calls.reminders import call_reminder_sweep
from .config import Settings
from .eta.followup import Messenger, eod_sweep
from .llm import LLM
from .mom.graph import GraphClient
from .mom.pipeline import TeamsAdapter, mom_sweep

log = logging.getLogger(__name__)


def build_scheduler(
    app: Messenger, settings: Settings, llm: LLM | None = None, graph: GraphClient | None = None
) -> AsyncIOScheduler:
    """Create (but don't start) the scheduler: EOD sweep, client-call reminders and (if possible) MOMs."""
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
    if llm is not None and graph is not None:
        scheduler.add_job(
            mom_sweep,
            IntervalTrigger(minutes=5, timezone=settings.tz),
            kwargs=dict(teams=TeamsAdapter(app), graph=graph, llm=llm, settings=settings),
            id="mom-sweep",
            name="MOMs for ended meetings",
            replace_existing=True,
            coalesce=True,
            max_instances=1,
        )
    else:
        log.info("MOM polling is off (needs Claude and CLIENT_ID/CLIENT_SECRET/TENANT_ID)")
    return scheduler
