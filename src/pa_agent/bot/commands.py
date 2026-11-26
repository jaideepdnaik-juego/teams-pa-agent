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
    "- **assign <what> to <who> by <when>**: create a task for someone, "
    "e.g. _assign UI fixes to @Ravi by Friday_\n"
    "- **mytasks**: list your open tasks; **tasks @someone**: list theirs\n"
    "- **done <id>**: mark a task as finished (or just reply **done** in the thread)\n"
    "- **reschedule <id> <when>**: change a deadline, e.g. _reschedule 12 Monday noon_\n"
    "- **cancel <id>**: drop a task that's no longer needed\n"
    "- **addcall <name> every <day> <time> with @people**: weekly client call; I DM a brief before it\n"
    "- **calls** / **removecall <id>**: list or remove client calls\n"
    "- **mom**: (in a meeting's chat) DM the minutes of that meeting; I also do this automatically "
    "when a meeting I'm in ends with transcription on\n"
    "- **eod**: (admins) run the end-of-day follow-up now\n\n"
    "When someone writes an ETA like _\"I'll share the build by 5pm\"_ in a chat or channel I'm in, "
    "I track it and follow up at end of day if it's overdue."
)


@dataclass(frozen=True)
class Command:
    name: str
    args: str = ""


_KNOWN = {
    "help", "whoami", "ping", "hello", "hi", "aicheck",
    "done", "mytasks", "tasks", "eod", "assign", "reschedule", "cancel",
    "addcall", "calls", "removecall", "mom", "minutes",
}
_ALIASES = {"hello": "help", "hi": "help", "minutes": "mom"}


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
