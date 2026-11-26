"""Claude backend via the Claude Agent SDK.

Auth is picked up by the bundled Claude CLI from the environment:
  CLAUDE_CODE_OAUTH_TOKEN  -> your Claude subscription (Pro/Max Agent SDK credit)
  ANTHROPIC_API_KEY        -> pay-as-you-go API
The agent runs with every built-in tool disabled: it only reads the prompt and writes text/JSON.
"""

from __future__ import annotations

import asyncio
import json
import logging
import tempfile
from typing import Any

from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query

from ..config import Settings
from .base import LLMError, Tier

log = logging.getLogger(__name__)


class ClaudeLLM:
    def __init__(self, settings: Settings, max_concurrency: int = 2):
        self._settings = settings
        self._models = {"fast": settings.claude_fast_model, "smart": settings.claude_smart_model}
        self._sem = asyncio.Semaphore(max_concurrency)
        self._cwd = tempfile.mkdtemp(prefix="pa-llm-")

    def _options(self, system: str, tier: Tier, output_format: dict | None = None) -> ClaudeAgentOptions:
        return ClaudeAgentOptions(
            system_prompt=system or None,
            model=self._models[tier],
            tools=[],  # no file/shell/web tools: text in, text out
            setting_sources=[],  # ignore any CLAUDE.md / user settings on the host
            max_turns=3,
            cwd=self._cwd,
            output_format=output_format,
        )

    async def _run(self, prompt: str, options: ClaudeAgentOptions) -> ResultMessage:
        async with self._sem:
            result: ResultMessage | None = None

            async def consume() -> None:
                nonlocal result
                async for msg in query(prompt=prompt, options=options):
                    if isinstance(msg, ResultMessage):
                        result = msg

            try:
                await asyncio.wait_for(consume(), timeout=self._settings.claude_timeout_seconds)
            except TimeoutError as e:
                raise LLMError("Claude timed out") from e
            except Exception as e:  # CLI not found, auth failure, etc.
                raise LLMError(f"Claude call failed: {e}") from e

        if result is None:
            raise LLMError("Claude returned no result")
        if result.is_error:
            raise LLMError(f"Claude error: {result.subtype} {result.errors or result.result or ''}".strip())
        if result.total_cost_usd is not None:
            log.debug("Claude call cost ~$%.4f (%s)", result.total_cost_usd, options.model)
        return result

    async def complete(self, prompt: str, *, system: str = "", tier: Tier = "fast") -> str:
        res = await self._run(prompt, self._options(system, tier))
        return (res.result or "").strip()

    async def extract(
        self, prompt: str, schema: dict[str, Any], *, system: str = "", tier: Tier = "fast"
    ) -> dict[str, Any]:
        res = await self._run(prompt, self._options(system, tier, {"type": "json_schema", "schema": schema}))
        data = res.structured_output
        if data is None and res.result:
            try:
                data = json.loads(res.result)
            except json.JSONDecodeError as e:
                raise LLMError("Claude did not return valid JSON") from e
        if not isinstance(data, dict):
            raise LLMError("Claude did not return a JSON object")
        return data
