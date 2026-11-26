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


class FakeApp:
    """Records proactive sends (App.send / App.reply). Conversation ids in `fail_for` raise."""

    def __init__(self, fail_for: set[str] | None = None):
        self.sent: list[dict] = []
        self.fail_for = fail_for or set()

    def _text(self, activity) -> str:
        return activity if isinstance(activity, str) else activity.text

    async def send(self, conversation_id, activity, *, service_url=None):
        if conversation_id in self.fail_for:
            raise RuntimeError("send failed")
        self.sent.append(dict(kind="send", conv=conversation_id, thread=None, text=self._text(activity),
                              activity=activity, service_url=service_url))

    async def reply(self, conversation_id, message_id, activity, *, service_url=None):
        if conversation_id in self.fail_for:
            raise RuntimeError("reply failed")
        self.sent.append(dict(kind="reply", conv=conversation_id, thread=message_id, text=self._text(activity),
                              activity=activity, service_url=service_url))
