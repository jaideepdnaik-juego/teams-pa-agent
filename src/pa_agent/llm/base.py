"""LLM interface used by the rest of the app, so the backend (subscription, API key, fake) is swappable."""

from __future__ import annotations

from typing import Any, Literal, Protocol

Tier = Literal["fast", "smart"]


class LLMError(RuntimeError):
    """Raised when the model call fails or returns something unusable."""


class LLM(Protocol):
    async def complete(self, prompt: str, *, system: str = "", tier: Tier = "fast") -> str:
        """Return a plain-text completion."""
        ...

    async def extract(
        self, prompt: str, schema: dict[str, Any], *, system: str = "", tier: Tier = "fast"
    ) -> dict[str, Any]:
        """Return a JSON object matching `schema`."""
        ...
