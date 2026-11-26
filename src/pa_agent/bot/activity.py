"""Helpers for reading Teams message activities."""

from __future__ import annotations

import html
import re

from microsoft_teams.api import Account, MentionEntity, MessageActivity

_TAG = re.compile(r"<[^>]+>")
_MESSAGE_ID = re.compile(r";messageid=(\d+)")


def plain_text(activity: MessageActivity) -> str:
    """Message text without the bot's own @mention, HTML or <at> tags.

    "<at>PA Agent</at> assign X to <at>Ravi</at>" -> "assign X to Ravi". (The SDK's strip_mentions_text
    removes every mention, which would lose the people being talked about.)
    """
    text = activity.text or ""
    bot_id = activity.recipient.id if activity.recipient else None
    for e in activity.entities or []:
        if isinstance(e, MentionEntity) and e.mentioned and e.mentioned.id == bot_id and e.text:
            text = text.replace(e.text, " ")
    text = _TAG.sub(" ", text)
    return " ".join(html.unescape(text).split())


def base_conversation_id(conversation_id: str) -> str:
    """Channel thread replies arrive as '19:...@thread.tacv2;messageid=123'. Strip the thread suffix."""
    return conversation_id.split(";", 1)[0]


def thread_root(activity: MessageActivity) -> str | None:
    """Id of the root message of the channel reply chain this message is in (its own id if top-level).

    Group and 1:1 chats have no reply chains, so this is None there.
    """
    if (activity.conversation.conversation_type or "") != "channel":
        return None
    cd = activity.channel_data
    chain = getattr(cd, "reply_chain", None) if cd else None
    if chain is not None and getattr(chain, "id", None):
        return chain.id
    m = _MESSAGE_ID.search(activity.conversation.id)
    return m.group(1) if m else activity.id


def mentioned_accounts(activity: MessageActivity) -> list[Account]:
    """People @mentioned in the message, excluding the bot itself."""
    bot_id = activity.recipient.id if activity.recipient else None
    return [
        e.mentioned
        for e in activity.entities or []
        if isinstance(e, MentionEntity) and e.mentioned and e.mentioned.id != bot_id
    ]
