"""Turn a Teams WebVTT transcript into compact 'Speaker: text' lines for the model."""

from __future__ import annotations

import html
import re

_VOICE = re.compile(r"<v\s+([^>]+)>(.*?)(?:</v>|$)", re.DOTALL)
_TAG = re.compile(r"<[^>]+>")
_TIMING = re.compile(r"^\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3}\s+-->")

MAX_CHARS = 120_000  # ~30k tokens; longer transcripts keep the start and the end


def parse_vtt(vtt: str) -> list[tuple[str, str]]:
    """[(speaker, text)] with consecutive lines from the same speaker merged."""
    turns: list[tuple[str, str]] = []
    for block in re.split(r"\r?\n\s*\r?\n", vtt.strip()):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        timing = next((i for i, ln in enumerate(lines) if _TIMING.match(ln)), None)
        if timing is None:
            continue  # header, NOTE or STYLE block
        payload = " ".join(lines[timing + 1 :])
        m = _VOICE.search(payload)
        speaker, text = (m.group(1).strip(), m.group(2)) if m else ("Unknown", payload)
        text = " ".join(html.unescape(_TAG.sub("", text)).split())
        if not text:
            continue
        if turns and turns[-1][0] == speaker:
            turns[-1] = (speaker, f"{turns[-1][1]} {text}")
        else:
            turns.append((speaker, text))
    return turns


def transcript_text(turns: list[tuple[str, str]], max_chars: int = MAX_CHARS) -> str:
    text = "\n".join(f"{s}: {t}" for s, t in turns)
    if len(text) <= max_chars:
        return text
    half = max_chars // 2
    return f"{text[:half]}\n[... middle of the meeting omitted for length ...]\n{text[-half:]}"


def speakers(turns: list[tuple[str, str]]) -> list[str]:
    return list(dict.fromkeys(s for s, _ in turns if s != "Unknown"))
