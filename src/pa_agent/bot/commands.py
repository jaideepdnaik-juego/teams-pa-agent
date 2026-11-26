"""Lightweight parsing of direct commands sent to the bot (after the @mention is stripped)."""

from __future__ import annotations

import re
from dataclasses import dataclass

HELP_TEXT = (
    "Hi! I'm your **Project Analyst** bot. Here's what I can do:\n\n"
    "- **help**: show this message\n"
    "- **whoami**: show your Teams IDs (useful for setup)\n"
    "- **ping**: check that I'm alive\n"
    "- **aicheck**: check that my Claude connection works\n"
    "- **mytasks**: list your open tasks\n"
    "- **done <id>**: mark a task as finished (or just reply **done** in the thread)\n"
    "- **eod**: (admins) run the end-of-day follow-up now\n\n"
    "When someone writes an ETA like _\"I'll share the build by 5pm\"_ in a chat or channel I'm in, "
    "I track it and follow up at end of day if it's overdue.\n\n"
    "_Coming soon: client-call reminders, MOMs and task assignment._"
)


@dataclass(frozen=True)
class Command:
    name: str
    args: str = ""


_KNOWN = {"help", "whoami", "ping", "hello", "hi", "aicheck", "done", "mytasks", "tasks", "eod", "assign"}
_ALIASES = {"hello": "help", "hi": "help", "tasks": "mytasks"}


def parse_command(text: str | None) -> Command | None:
    """Return a Command if the text starts with a known keyword, else None."""
    if not text:
        return None
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned:
        return None
    if re.match(r"(?i)^my\s+tasks\b", cleaned):
        return Command("mytasks")
    first, _, rest = cleaned.partition(" ")
    word = first.lower().strip("!?.,:/")
    if word in _KNOWN:
        return Command(_ALIASES.get(word, word), rest.strip())
    return None
