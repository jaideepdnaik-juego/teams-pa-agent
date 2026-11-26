"""Teams activity handlers."""

from __future__ import annotations

import logging

from microsoft_teams.api import InstalledActivity, MessageActivity
from microsoft_teams.apps import ActivityContext, App

from ..db import repo
from ..llm import LLM, LLMError
from .commands import HELP_TEXT, parse_command

log = logging.getLogger(__name__)


def _clean_text(activity: MessageActivity) -> str:
    """Message text with any @mention tags of the bot removed."""
    if activity.recipient:
        activity.strip_mentions_text()
    return (activity.text or "").strip()


def remember(activity) -> None:
    """Store the user and conversation so the bot can message them proactively later."""
    try:
        conv = activity.conversation
        ctype = conv.conversation_type or "personal"
        cd = activity.channel_data
        team = getattr(cd, "team", None) if cd else None
        channel = getattr(cd, "channel", None) if cd else None
        repo.upsert_conversation(
            conv.id,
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
                personal_conversation_id=conv.id if ctype == "personal" else None,
            )
    except Exception:  # never let bookkeeping break a reply
        log.exception("Failed to record conversation/person")


def register_handlers(app: App, llm: LLM | None) -> None:
    @app.on_install_add
    async def on_install(ctx: ActivityContext[InstalledActivity]) -> None:
        log.info("Installed in conversation %s", ctx.activity.conversation.id)
        remember(ctx.activity)
        await ctx.send(HELP_TEXT)

    @app.on_message
    async def on_message(ctx: ActivityContext[MessageActivity]) -> None:
        activity = ctx.activity
        remember(activity)
        conv = activity.conversation
        is_personal = (conv.conversation_type or "personal") == "personal"
        addressed = is_personal or activity.is_recipient_mentioned()
        text = _clean_text(activity)

        if not addressed:
            # Channel/group message not aimed at the bot: later used for ETA capture.
            return

        cmd = parse_command(text)
        if cmd is None:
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
        elif cmd.name == "whoami":
            user = activity.from_
            await ctx.send(
                f"**Name:** {user.name}\n\n"
                f"**Entra object ID:** `{user.aad_object_id}`\n\n"
                f"**Conversation ID:** `{conv.id}`\n\n"
                f"**Conversation type:** {conv.conversation_type}"
            )
