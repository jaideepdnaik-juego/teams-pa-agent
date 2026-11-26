"""Lightweight parsing of direct commands sent to the bot (after the @mention is stripped)."""

from __future__ import annotations

import re
from dataclasses import dataclass

HELP_TEXT = (
    "Hi! I'm your **Project Analyst** bot. Here's what I can do:\n\n"
    "- **help**: show this message\n"
    "- **whoami**: show your Teams IDs (useful for setup)\n"
    "- **ping**: check that I'm alive\n"
    "- **aicheck**: check that my Claude connection works\n\n"
    "_More is coming soon: ETA follow-ups, client-call reminders, MOMs and task assignment._"
)


@dataclass(frozen=True)
class Command:
    name: str
    args: str = ""


_KNOWN = {"help", "whoami", "ping", "hello", "hi", "aicheck"}


def parse_command(text: str | None) -> Command | None:
    """Return a Command if the text starts with a known keyword, else None."""
    if not text:
        return None
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned:
        return None
    first, _, rest = cleaned.partition(" ")
    word = first.lower().strip("!?.,:/")
    if word in _KNOWN:
        if word in {"hello", "hi"}:
            word = "help"
        return Command(word, rest.strip())
    return None
