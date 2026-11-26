"""Teams activity handlers."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from typing import Any

from microsoft_teams.api import (
    InstalledActivity,
    MeetingEndEventActivity,
    MeetingStartEventActivity,
    MessageActivity,
)
from microsoft_teams.apps import ActivityContext, App

from ..calls.commands import add_call, list_calls, remove_call
from ..config import Settings
from ..db import repo
from ..db.models import utcnow
from ..mom.events import record_meeting_end, record_meeting_start, request_mom
from ..mom.graph import GraphClient
from ..mom.pipeline import TeamsAdapter, TeamsPort, dm, generate_mom
from ..timeutil import aware_to_naive_utc
from ..eta.capture import ack_text, capture_eta
from ..eta.extract import looks_like_commitment
from ..eta.followup import eod_sweep
from ..llm import LLM, LLMError
from .activity import base_conversation_id, mentioned_accounts, plain_text, thread_root
from .assign import assign_task
from .commands import HELP_TEXT, parse_command
from .people import MemberLookup, enrich_mentions, resolve_person
from .task_commands import (
    cancel_by_id,
    complete_by_id,
    complete_in_context,
    my_tasks_text,
    parse_done,
    reschedule,
    tasks_of_text,
)

log = logging.getLogger(__name__)

_background: set[asyncio.Task] = set()


def spawn(coro: Coroutine[Any, Any, Any], name: str) -> asyncio.Task:
    """Run work (e.g. a model call) after the handler returns, so Teams gets its HTTP 200 quickly."""

    async def guarded() -> None:
        try:
            await coro
        except Exception:
            log.exception("Background job %s failed", name)

    task = asyncio.create_task(guarded(), name=name)
    _background.add(task)
    task.add_done_callback(_background.discard)
    return task


def remember(activity) -> None:
    """Store the user and conversation so the bot can message them proactively later."""
    try:
        conv = activity.conversation
        conv_id = base_conversation_id(conv.id)
        ctype = conv.conversation_type or "personal"
        cd = activity.channel_data
        team = getattr(cd, "team", None) if cd else None
        channel = getattr(cd, "channel", None) if cd else None
        repo.upsert_conversation(
            conv_id,
            ctype,
            name=getattr(conv, "name", None) or getattr(channel, "name", None),
            team_id=getattr(team, "id", None),
            channel_id=getattr(channel, "id", None),
            service_url=activity.service_url,
        )
        user = activity.from_
        if user and user.aad_object_id:
            repo.upsert_person(
                user.aad_object_id,
                user.name or "",
                teams_id=user.id,
                personal_conversation_id=conv_id if ctype == "personal" else None,
            )
    except Exception:  # never let bookkeeping break a reply
        log.exception("Failed to record conversation/person")


async def _capture_and_ack(
    ctx: ActivityContext[MessageActivity], llm: LLM, settings: Settings, *, addressed: bool
) -> None:
    activity = ctx.activity
    task = await capture_eta(activity, llm, settings)
    if task is None:
        if addressed:
            await ctx.send("I didn't catch that. Type **help** to see what I can do.")
        return
    if addressed or settings.eta_ack == "reply":
        text = ack_text(task, activity.from_.aad_object_id, settings)
        # In a channel, send() already lands in the thread; in chats, quote the message for context.
        if activity.conversation.conversation_type == "channel":
            await ctx.send(text)
        else:
            await ctx.reply(text)


def handle_done(activity: MessageActivity, text: str, settings: Settings, *, addressed: bool) -> str | None:
    """Reply text for a 'done' message, or None to stay silent."""
    is_marker, task_id = parse_done(text)
    if not is_marker:
        # Addressed "done <something else>", e.g. "done build": ask for the id.
        return "Tell me which task: **done <id>**. Send **mytasks** to see the ids." if addressed else None
    user = activity.from_.aad_object_id
    if task_id is not None:
        return complete_by_id(task_id, user, settings)
    if (activity.conversation.conversation_type or "personal") == "personal":
        reply = complete_in_context(user, settings)
    else:
        reply = complete_in_context(
            user,
            settings,
            conversation_id=base_conversation_id(activity.conversation.id),
            thread_id=thread_root(activity),
        )
    if reply is None and addressed:
        return "You have no open tasks here. Send **mytasks** to see all of yours."
    return reply


def member_lookup(ctx: ActivityContext[MessageActivity]) -> MemberLookup:
    conv_id = base_conversation_id(ctx.activity.conversation.id)

    async def lookup(member_id: str):
        return await ctx.api.conversations.members(conv_id).get(member_id)

    return lookup


async def _assign(ctx: ActivityContext[MessageActivity], app: App, text: str, llm: LLM | None, settings: Settings) -> None:
    mentioned = await enrich_mentions(mentioned_accounts(ctx.activity), member_lookup(ctx))
    outcome = await assign_task(text, ctx.activity, mentioned, llm, settings)
    await ctx.send(outcome.reply)
    if outcome.dm:
        conv_id, dm_text = outcome.dm
        conv = repo.get_conversation(conv_id)
        try:
            await app.send(conv_id, dm_text, service_url=conv.service_url if conv else None)
        except Exception:
            log.exception("Could not DM the assignee of task #%s", outcome.task.id if outcome.task else "?")
            await ctx.send("⚠️ I saved the task but couldn't message them. Please let them know.")


async def handle_mom(
    ctx: ActivityContext[MessageActivity],
    teams: TeamsPort,
    graph: GraphClient | None,
    llm: LLM | None,
    settings: Settings,
) -> None:
    """'mom' in a meeting chat: write the minutes now (or keep polling), and DM them."""
    if llm is None or graph is None:
        await ctx.send("MOMs need Claude and the bot's Teams credentials (CLIENT_ID, CLIENT_SECRET, TENANT_ID).")
        return
    meeting = request_mom(ctx.activity, utcnow())
    if isinstance(meeting, str):
        await ctx.send(meeting)
        return
    requester = ctx.activity.from_.aad_object_id
    if meeting.mom_posted_at:
        if requester and await dm(teams, requester, meeting.mom_text or ""):
            await ctx.send("I already wrote the minutes for this meeting. I've DMed you a copy.")
        else:
            await ctx.send("I already wrote the minutes for this meeting, but I can't DM you: send me **hi** 1:1 first.")
        return

    await ctx.send("📝 Working on the minutes. I'll DM them when they're ready.")
    outcome = await generate_mom(meeting, teams=teams, graph=graph, llm=llm, settings=settings)
    if outcome.status == "posted":
        await ctx.send(f"✅ Minutes sent by DM to {outcome.sent_to} people.")
    elif outcome.status == "not_ready":
        hours = f"{settings.mom_give_up_hours:g}"
        await ctx.send(
            "The transcript isn't available yet. Teams can take a few minutes after the meeting ends, and "
            f"transcription must have been on. I'll keep checking for the next {hours} hours and DM the minutes."
        )
    else:
        await ctx.send(f"⚠️ {outcome.message}")


def register_handlers(app: App, llm: LLM | None, settings: Settings, graph: GraphClient | None = None) -> None:
    teams = TeamsAdapter(app)

    @app.on_install_add
    async def on_install(ctx: ActivityContext[InstalledActivity]) -> None:
        log.info("Installed in conversation %s", ctx.activity.conversation.id)
        remember(ctx.activity)
        await ctx.send(HELP_TEXT)

    @app.on_meeting_start
    async def on_meeting_start(ctx: ActivityContext[MeetingStartEventActivity]) -> None:
        v = ctx.activity.value
        m = record_meeting_start(
            v.id, base_conversation_id(ctx.activity.conversation.id), v.title, aware_to_naive_utc(v.start_time)
        )
        log.info("Meeting started: #%s %r", m.id, v.title)

    @app.on_meeting_end
    async def on_meeting_end(ctx: ActivityContext[MeetingEndEventActivity]) -> None:
        v = ctx.activity.value
        m = record_meeting_end(
            v.id, base_conversation_id(ctx.activity.conversation.id), v.title, aware_to_naive_utc(v.end_time)
        )
        log.info("Meeting ended: #%s %r, minutes will follow once the transcript is ready", m.id, v.title)

    @app.on_message
    async def on_message(ctx: ActivityContext[MessageActivity]) -> None:
        activity = ctx.activity
        remember(activity)
        conv = activity.conversation
        is_personal = (conv.conversation_type or "personal") == "personal"
        addressed = is_personal or activity.is_recipient_mentioned()
        text = plain_text(activity)

        if not addressed:
            # Channel/group message not aimed at the bot: a "done" marker, or maybe an ETA.
            if parse_done(text)[0]:
                if reply := handle_done(activity, text, settings, addressed=False):
                    await ctx.send(reply)
                return
            if llm is not None and settings.eta_capture:
                spawn(_capture_and_ack(ctx, llm, settings, addressed=False), "eta-capture")
            return

        cmd = parse_command(text)
        if cmd is None:
            # e.g. "@PA Agent I'll send the report by Friday"
            if llm is not None and settings.eta_capture and looks_like_commitment(text):
                spawn(_capture_and_ack(ctx, llm, settings, addressed=True), "eta-capture")
                return
            await ctx.send("I didn't catch that. Type **help** to see what I can do.")
            return

        if cmd.name == "help":
            await ctx.send(HELP_TEXT)
        elif cmd.name == "ping":
            await ctx.send("pong 🏓")
        elif cmd.name == "aicheck":
            if llm is None:
                await ctx.send("Claude isn't configured yet. Set CLAUDE_CODE_OAUTH_TOKEN in .env.")
                return
            try:
                reply = await llm.complete("Reply with one short, friendly sentence confirming you're online.")
                await ctx.send(f"✅ Claude is connected: _{reply}_")
            except LLMError as e:
                log.exception("aicheck failed")
                await ctx.send(f"❌ Claude call failed: {e}")
        elif cmd.name == "done":
            await ctx.send(handle_done(activity, text, settings, addressed=True))
        elif cmd.name == "mytasks":
            await ctx.send(my_tasks_text(activity.from_.aad_object_id, settings))
        elif cmd.name == "tasks":
            if not cmd.args:
                await ctx.send(my_tasks_text(activity.from_.aad_object_id, settings))
                return
            mentioned = await enrich_mentions(mentioned_accounts(activity), member_lookup(ctx))
            who = resolve_person(cmd.args, activity.from_, mentioned)
            await ctx.send(who if isinstance(who, str) else tasks_of_text(who.aad_id, who.name, settings))
        elif cmd.name == "cancel":
            await ctx.send(cancel_by_id(cmd.args, activity.from_.aad_object_id, settings))
        elif cmd.name == "reschedule":

            async def run_reschedule() -> None:
                await ctx.send(await reschedule(cmd.args, activity.from_.aad_object_id, llm, settings))

            spawn(run_reschedule(), "reschedule")
        elif cmd.name == "addcall":
            mentioned = await enrich_mentions(mentioned_accounts(activity), member_lookup(ctx))
            await ctx.send(add_call(text, activity, mentioned, settings))
        elif cmd.name == "calls":
            await ctx.send(list_calls(settings))
        elif cmd.name == "removecall":
            await ctx.send(remove_call(cmd.args, activity.from_.aad_object_id, settings))
        elif cmd.name == "mom":
            spawn(handle_mom(ctx, teams, graph, llm, settings), "mom")
        elif cmd.name == "assign":
            spawn(_assign(ctx, app, text, llm, settings), "assign")
        elif cmd.name == "eod":
            if activity.from_.aad_object_id not in settings.admin_ids:
                await ctx.send("Only PA admins (PA_ADMIN_IDS) can run the EOD sweep.")
                return
            await ctx.send("Running the EOD sweep now…")

            async def run_sweep() -> None:
                report = await eod_sweep(app, settings)
                await ctx.send(f"EOD sweep finished: {report}.")

            spawn(run_sweep(), "eod-sweep-manual")
        elif cmd.name == "whoami":
            user = activity.from_
            await ctx.send(
                f"**Name:** {user.name}\n\n"
                f"**Entra object ID:** `{user.aad_object_id}`\n\n"
                f"**Conversation ID:** `{conv.id}`\n\n"
                f"**Conversation type:** {conv.conversation_type}"
            )
