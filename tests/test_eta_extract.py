from datetime import datetime, time
from zoneinfo import ZoneInfo

import pytest

from pa_agent.eta.extract import SCHEMA, extract_commitment, interpret, looks_like_commitment
from pa_agent.llm import LLMError
from tests.fakes import FakeLLM

IST = ZoneInfo("Asia/Kolkata")
# Thu 26 Nov 2026, 14:00 IST
SENT_UTC = datetime(2026, 11, 26, 8, 30)


@pytest.mark.parametrize(
    "text",
    [
        "I'll share the build by 5pm",
        "I’ll send the APK by EOD",
        "will push the fix tomorrow noon",
        "ETA for the art pass is Friday",
        "we'll have the QA report ready by 26/11",
        "Will update the doc in 2 hours",
        "Sure, by 5 I will share it",
    ],
)
def test_prefilter_passes_commitments(text):
    assert looks_like_commitment(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        None,
        "ok",
        "thanks!",
        "Good morning team",  # time word, no commitment cue
        "I will look into it",  # commitment cue, no time
        "Can you share the build by 5pm?",  # question
        "lunch?",
        "Merged the PR, please review",
    ],
)
def test_prefilter_rejects_chatter(text):
    assert not looks_like_commitment(text)


def _data(**kw):
    base = dict(
        is_commitment=True,
        task_title="Share the build",
        owner="speaker",
        due_at_local_iso="2026-11-26T17:00:00",
        confidence=0.9,
    )
    base.update(kw)
    return base


def test_interpret_converts_local_to_utc():
    c = interpret(_data(), SENT_UTC, IST, 0.7)
    assert c.title == "Share the build"
    assert c.owner == "speaker"
    assert c.due_at == datetime(2026, 11, 26, 11, 30)  # 17:00 IST
    assert c.confidence == 0.9


def test_interpret_accepts_explicit_offset():
    c = interpret(_data(due_at_local_iso="2026-11-26T17:00:00+05:30"), SENT_UTC, IST, 0.7)
    assert c.due_at == datetime(2026, 11, 26, 11, 30)


@pytest.mark.parametrize(
    "overrides",
    [
        dict(is_commitment=False),
        dict(confidence=0.5),
        dict(confidence="high"),
        dict(task_title="   "),
        dict(due_at_local_iso=None),
        dict(due_at_local_iso="by friday"),
        dict(due_at_local_iso="2026-11-26T10:00:00"),  # already in the past
        dict(due_at_local_iso="2027-06-01T18:30:00"),  # absurdly far out
    ],
)
def test_interpret_rejects(overrides):
    assert interpret(_data(**overrides), SENT_UTC, IST, 0.7) is None


@pytest.mark.parametrize("owner,expected", [("", "speaker"), ("Me", "speaker"), ("Ravi", "Ravi")])
def test_interpret_owner(owner, expected):
    assert interpret(_data(owner=owner), SENT_UTC, IST, 0.7).owner == expected


def test_interpret_normalises_title_whitespace():
    assert interpret(_data(task_title="  Share \n the   build "), SENT_UTC, IST, 0.7).title == "Share the build"


async def _extract(llm, text):
    return await extract_commitment(
        llm, text, speaker="Ravi Kumar", sent_at_utc=SENT_UTC, tz=IST, eod=time(18, 30)
    )


async def test_extract_skips_model_for_chatter():
    llm = FakeLLM(data=_data())
    assert await _extract(llm, "thanks, looks good") is None
    assert llm.calls == []


async def test_extract_prompt_has_local_context():
    llm = FakeLLM(data=_data())
    c = await _extract(llm, "I'll share the build by 5pm")
    assert c is not None and c.title == "Share the build"
    [(kind, prompt)] = llm.calls
    assert kind == "extract"
    assert "Thursday 2026-11-26 14:00" in prompt
    assert "EOD): 18:30" in prompt
    assert "Speaker: Ravi Kumar" in prompt
    assert "I'll share the build by 5pm" in prompt


async def test_extract_swallows_llm_errors():
    class Boom(FakeLLM):
        async def extract(self, *a, **kw):
            raise LLMError("down")

    assert await _extract(Boom(), "I'll share the build by 5pm") is None


def test_schema_requires_all_fields():
    assert set(SCHEMA["required"]) == set(SCHEMA["properties"])


async def test_resolve_when():
    from pa_agent.eta.extract import resolve_when

    llm = FakeLLM(data={"due_at_local_iso": "2026-11-27T18:30:00"})
    due = await resolve_when(llm, "Friday", sent_at_utc=SENT_UTC, tz=IST, eod=time(18, 30))
    assert due == datetime(2026, 11, 27, 13, 0)
    [(_, prompt)] = llm.calls
    assert "Thursday 2026-11-26 14:00" in prompt and '"""Friday"""' in prompt

    for bad in ({"due_at_local_iso": None}, {"due_at_local_iso": "2026-11-20T10:00:00"}, {}):
        assert await resolve_when(FakeLLM(data=bad), "x", sent_at_utc=SENT_UTC, tz=IST, eod=time(18, 30)) is None

    class Boom(FakeLLM):
        async def extract(self, *a, **kw):
            raise LLMError("down")

    assert await resolve_when(Boom(), "Friday", sent_at_utc=SENT_UTC, tz=IST, eod=time(18, 30)) is None
