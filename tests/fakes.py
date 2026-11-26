"""Test doubles."""

from __future__ import annotations

from typing import Any, Callable


class FakeLLM:
    """Returns canned answers; records every prompt it receives."""

    def __init__(self, text: str = "", data: dict[str, Any] | Callable[[str], dict[str, Any]] | None = None):
        self.text = text
        self.data = data or {}
        self.calls: list[tuple[str, str]] = []

    async def complete(self, prompt: str, *, system: str = "", tier: str = "fast") -> str:
        self.calls.append(("complete", prompt))
        return self.text

    async def extract(self, prompt: str, schema: dict, *, system: str = "", tier: str = "fast") -> dict:
        self.calls.append(("extract", prompt))
        return self.data(prompt) if callable(self.data) else self.data


class FakeContext:
    """Just enough of microsoft_teams.apps.ActivityContext for handler logic: records what was sent."""

    def __init__(self, activity):
        self.activity = activity
        self.sent: list[tuple[str, object]] = []

    async def send(self, message):
        self.sent.append(("send", message))

    async def reply(self, message):
        self.sent.append(("reply", message))
