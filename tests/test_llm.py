import pytest
from claude_agent_sdk import ResultMessage

from pa_agent.config import Settings
from pa_agent.llm import claude as claude_mod
from pa_agent.llm import ClaudeLLM, LLMError


def _result(**kw):
    base = dict(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=1, session_id="s")
    base.update(kw)
    return ResultMessage(**base)


def _patch_query(monkeypatch, msg):
    async def fake_query(*, prompt, options):
        fake_query.options = options
        yield msg

    monkeypatch.setattr(claude_mod, "query", fake_query)
    return fake_query


async def test_complete_uses_fast_model_and_no_tools(monkeypatch):
    fq = _patch_query(monkeypatch, _result(result="  hello  "))
    llm = ClaudeLLM(Settings(_env_file=None))
    assert await llm.complete("hi") == "hello"
    assert fq.options.model == "haiku"
    assert fq.options.tools == []


async def test_extract_structured(monkeypatch):
    fq = _patch_query(monkeypatch, _result(structured_output={"a": 1}))
    llm = ClaudeLLM(Settings(_env_file=None))
    assert await llm.extract("x", {"type": "object"}, tier="smart") == {"a": 1}
    assert fq.options.model == "sonnet"
    assert fq.options.output_format["type"] == "json_schema"


async def test_extract_falls_back_to_json_text(monkeypatch):
    _patch_query(monkeypatch, _result(result='{"b": 2}'))
    assert await ClaudeLLM(Settings(_env_file=None)).extract("x", {}) == {"b": 2}


async def test_error_result(monkeypatch):
    _patch_query(monkeypatch, _result(is_error=True, subtype="error_during_execution"))
    with pytest.raises(LLMError):
        await ClaudeLLM(Settings(_env_file=None)).complete("x")
