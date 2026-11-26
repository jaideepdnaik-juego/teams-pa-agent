"""Detect commitments ("I'll share the build by 5pm") in chat messages.

Two stages, to keep model usage low:
  1. `looks_like_commitment`: a cheap regex pre-filter. Most chat messages never reach the model.
  2. `extract_commitment`: one fast-tier (Haiku) structured extraction, then strict validation in `interpret`.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from ..llm import LLM, LLMError
from ..timeutil import to_local, to_naive_utc

log = logging.getLogger(__name__)

MAX_CHARS = 600  # longer messages are truncated before going to the model
MAX_HORIZON = timedelta(days=90)  # ETAs further out than this are treated as noise
PAST_GRACE = timedelta(minutes=5)

_APOS = "['’]?"  # Teams often sends curly apostrophes
_COMMIT_CUE = re.compile(
    rf"\b(i{_APOS}ll|we{_APOS}ll|will|shall|gonna|going to|plan(?:ning)? to|by|before|eta|within)\b",
    re.IGNORECASE,
)
_WEEKDAYS = r"mon(?:day)?|tue(?:s|sday)?|wed(?:nesday)?|thu(?:rs|rsday)?|fri(?:day)?|saturday|sunday"
_MONTHS = (
    r"january|february|march|april|june|july|august|september|october|november|december"
    r"|jan|feb|apr|jun|jul|aug|sept?|oct|nov|dec|may\s+\d{1,2}"
)
_TIME_CUE = re.compile(
    r"\b("
    r"eod|eow|cob|end of (?:the )?(?:day|week)|today|tonight|tomorrow|tmrw|tmr|tomo"
    r"|morning|afternoon|evening|noon|midnight|weekend|next week|this week"
    rf"|{_WEEKDAYS}|{_MONTHS}"
    r"|\d{1,2}(?::\d{2})?\s*(?:am|pm)|\d{1,2}:\d{2}|\d{1,2}(?:st|nd|rd|th)"
    r"|\d{1,2}[/-]\d{1,2}"
    r"|in (?:an?|\d+|a couple of|a few) (?:mins?|minutes?|hrs?|hours?|days?)"
    r"|by \d{1,2}\b"
    r")",
    re.IGNORECASE,
)


def looks_like_commitment(text: str | None) -> bool:
    """Cheap pre-filter: a future/commitment cue AND a time cue, not a question, at least 3 words."""
    if not text:
        return False
    t = text.strip()
    if len(t.split()) < 3 or t.endswith("?"):
        return False
    return bool(_COMMIT_CUE.search(t) and _TIME_CUE.search(t))


@dataclass(frozen=True)
class Commitment:
    title: str
    owner: str  # "speaker", or the name of whoever committed as written in the message
    due_at: datetime  # naive UTC
    confidence: float


SYSTEM = (
    "You extract work commitments from Microsoft Teams messages for a project tracker. "
    "Answer only with JSON matching the schema."
)

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "is_commitment": {"type": "boolean"},
        "task_title": {"type": "string"},
        "owner": {"type": "string"},
        "due_at_local_iso": {"type": ["string", "null"]},
        "confidence": {"type": "number"},
    },
    "required": ["is_commitment", "task_title", "owner", "due_at_local_iso", "confidence"],
    "additionalProperties": False,
}


DUE_RULES = (
    "the deadline as local ISO 8601 without offset (e.g. 2026-11-26T17:00:00), resolved against the "
    "message time. EOD/today/tonight = today at EOD. tomorrow with no time = tomorrow at EOD. A weekday "
    "with no time = the next such day at EOD. morning = 11:00, noon = 12:00, afternoon = 15:00. "
    "'in 2 hours' = message time + 2h. A bare hour like 'by 5' = the next 5 o'clock in working hours (17:00)."
)


def build_prompt(text: str, speaker: str, sent_at_local: datetime, eod: time) -> str:
    return (
        f"Message time: {sent_at_local:%A %Y-%m-%d %H:%M} ({sent_at_local.tzinfo})\n"
        f"End of working day (EOD): {eod:%H:%M}\n"
        f"Speaker: {speaker or 'unknown'}\n"
        f'Message: """{text[:MAX_CHARS]}"""\n\n'
        "Does someone commit to delivering something by a specific time?\n"
        "- is_commitment: true only for a concrete promise of future work with a deadline. False for "
        "questions, requests to others, things already done, or plans with no time.\n"
        '- task_title: short imperative summary, at most 8 words, e.g. "Share the build".\n'
        '- owner: "speaker" if the speaker commits, otherwise the committed person\'s name as written.\n'
        f"- due_at_local_iso: {DUE_RULES} null if there is no deadline.\n"
        "- confidence: 0 to 1."
    )


WHEN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"due_at_local_iso": {"type": ["string", "null"]}},
    "required": ["due_at_local_iso"],
    "additionalProperties": False,
}


def _check_due(raw: Any, sent_at_utc: datetime, tz: ZoneInfo) -> datetime | None:
    """Parse a model-provided local ISO time; None if missing, invalid, in the past or absurdly far out."""
    if not raw:
        return None
    try:
        due_utc = to_naive_utc(datetime.fromisoformat(str(raw)), tz)
    except ValueError:
        return None
    if due_utc < sent_at_utc - PAST_GRACE or due_utc > sent_at_utc + MAX_HORIZON:
        return None
    return due_utc


async def resolve_when(
    llm: LLM, phrase: str, *, sent_at_utc: datetime, tz: ZoneInfo, eod: time
) -> datetime | None:
    """Turn a deadline phrase ("Friday", "tomorrow 3pm", "EOD") into naive UTC with one fast-tier call."""
    now = to_local(sent_at_utc, tz)
    prompt = (
        f"Current time: {now:%A %Y-%m-%d %H:%M} ({now.tzinfo})\n"
        f"End of working day (EOD): {eod:%H:%M}\n"
        f'Deadline phrase: """{phrase[:200]}"""\n\n'
        f"- due_at_local_iso: {DUE_RULES} null if the phrase is not a deadline."
    )
    try:
        data = await llm.extract(prompt, WHEN_SCHEMA, system="You resolve deadline phrases to dates.", tier="fast")
    except LLMError:
        log.warning("Deadline resolution failed", exc_info=True)
        return None
    return _check_due(data.get("due_at_local_iso"), sent_at_utc, tz)


def interpret(
    data: dict[str, Any], sent_at_utc: datetime, tz: ZoneInfo, min_confidence: float
) -> Commitment | None:
    """Validate the model's answer. Returns None for anything not worth tracking."""
    if not data.get("is_commitment"):
        return None
    try:
        confidence = float(data.get("confidence") or 0)
    except (TypeError, ValueError):
        return None
    if confidence < min_confidence:
        return None
    title = " ".join(str(data.get("task_title") or "").split())[:200]
    if not title:
        return None
    due_utc = _check_due(data.get("due_at_local_iso"), sent_at_utc, tz)
    if due_utc is None:
        return None
    owner = str(data.get("owner") or "").strip()
    if owner.lower() in {"", "speaker", "me", "i", "myself", "the speaker"}:
        owner = "speaker"
    return Commitment(title=title, owner=owner, due_at=due_utc, confidence=confidence)


async def extract_commitment(
    llm: LLM,
    text: str,
    *,
    speaker: str,
    sent_at_utc: datetime,
    tz: ZoneInfo,
    eod: time,
    min_confidence: float = 0.7,
) -> Commitment | None:
    """Pre-filter, then ask the fast model. Never raises for model failures (logs and returns None)."""
    if not looks_like_commitment(text):
        return None
    prompt = build_prompt(text.strip(), speaker, to_local(sent_at_utc, tz), eod)
    try:
        data = await llm.extract(prompt, SCHEMA, system=SYSTEM, tier="fast")
    except LLMError:
        log.warning("ETA extraction failed", exc_info=True)
        return None
    result = interpret(data, sent_at_utc, tz, min_confidence)
    log.debug("ETA extraction %r -> %r (raw %r)", text[:80], result, data)
    return result
