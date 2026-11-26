import copy
from datetime import datetime

import pytest
from microsoft_teams.api import MessageActivity

from pa_agent.bot.activity import base_conversation_id, mentioned_accounts, plain_text, thread_root
from pa_agent.bot.handlers import remember
from pa_agent.config import Settings
from pa_agent.db import TaskSource, repo
from pa_agent.eta.capture import ack_text, capture_eta
from tests.fakes import FakeLLM

CHANNEL = "19:general@thread.tacv2"

BASE = {
    "type": "message",
    "id": "1764145800000",
    "timestamp": "2026-11-26T08:30:00.000Z",  # 14:00 IST
    "channelId": "msteams",
    "serviceUrl": "https://smba.trafficmanager.net/in/",
    "text": "<p>I&#39;ll share the build by 5pm</p>",
    "from": {"id": "29:priya", "name": "Priya Shah", "aadObjectId": "aad-priya"},
    "recipient": {"id": "28:bot", "name": "PA Agent"},
    "conversation": {"id": CHANNEL, "conversationType": "channel", "isGroup": True},
    "channelData": {"team": {"id": "19:team@thread.tacv2"}, "channel": {"id": CHANNEL, "name": "General"}},
}

EXTRACTED = dict(
    is_commitment=True,
    task_title="Share the build",
    owner="speaker",
    due_at_local_iso="2026-11-26T17:00:00",
    confidence=0.9,
)


def activity(**overrides) -> MessageActivity:
    data = copy.deepcopy(BASE)
    data.update(overrides)
    return MessageActivity.model_validate(data)


@pytest.fixture
def settings():
    return Settings(_env_file=None)


def test_activity_helpers():
    act = activity(
        text="<at>Ravi</at> will send it by <b>EOD</b> &amp; ping",
        entities=[
            {"type": "mention", "text": "<at>Ravi</at>", "mentioned": {"id": "29:ravi", "name": "Ravi Kumar"}},
            {"type": "mention", "text": "<at>PA Agent</at>", "mentioned": {"id": "28:bot", "name": "PA Agent"}},
        ],
    )
    assert plain_text(act) == "Ravi will send it by EOD & ping"
    assert [a.id for a in mentioned_accounts(act)] == ["29:ravi"]
    assert thread_root(act) == "1764145800000"  # top-level channel post is its own root
    assert base_conversation_id(f"{CHANNEL};messageid=111") == CHANNEL

    reply = activity(conversation={"id": f"{CHANNEL};messageid=111", "conversationType": "channel"})
    assert thread_root(reply) == "111"
    chat = activity(conversation={"id": "19:chat@thread.v2", "conversationType": "groupChat"})
    assert thread_root(chat) is None


async def test_capture_stores_task(db, settings):
    llm = FakeLLM(data=EXTRACTED)
    task = await capture_eta(activity(), llm, settings)

    assert task is not None and task.id
    assert task.title == "Share the build"
    assert (task.owner_aad_id, task.owner_name) == ("aad-priya", "Priya Shah")
    assert task.created_by_aad_id == "aad-priya"
    assert task.conversation_id == CHANNEL
    assert task.thread_id == "1764145800000"
    assert task.source_message_id == "1764145800000"
    assert task.source == TaskSource.CHAT
    assert task.due_at == datetime(2026, 11, 26, 11, 30)
    assert "I'll share the build by 5pm" in llm.calls[0][1]  # HTML was flattened
    assert [t.id for t in repo.open_tasks_for("aad-priya")] == [task.id]


async def test_capture_in_thread_reply_uses_base_conversation(db, settings):
    act = activity(id="1764145900000", conversation={"id": f"{CHANNEL};messageid=111", "conversationType": "channel"})
    task = await capture_eta(act, FakeLLM(data=EXTRACTED), settings)
    assert task.conversation_id == CHANNEL and task.thread_id == "111"


async def test_capture_ignores_redelivery(db, settings):
    llm = FakeLLM(data=EXTRACTED)
    assert await capture_eta(activity(), llm, settings) is not None
    assert await capture_eta(activity(), llm, settings) is None
    assert len(repo.open_tasks_for("aad-priya")) == 1


async def test_capture_respects_switches(db, settings):
    llm = FakeLLM(data=EXTRACTED)
    off = Settings(_env_file=None, ETA_CAPTURE=False)
    assert await capture_eta(activity(), llm, off) is None

    remember(activity())
    from pa_agent.db import Conversation, get_session

    with get_session() as s:
        c = s.get(Conversation, CHANNEL)
        c.track_etas = False
        s.add(c)
        s.commit()
    assert await capture_eta(activity(), llm, settings) is None
    assert llm.calls == []


async def test_capture_low_confidence_is_dropped(db, settings):
    assert await capture_eta(activity(), FakeLLM(data={**EXTRACTED, "confidence": 0.4}), settings) is None


async def test_capture_owner_from_mention(db, settings):
    act = activity(
        text="<at>Ravi</at> will share the build by 5pm",
        entities=[
            {
                "type": "mention",
                "text": "<at>Ravi</at>",
                "mentioned": {"id": "29:ravi", "name": "Ravi Kumar", "aadObjectId": "aad-ravi"},
            }
        ],
    )
    task = await capture_eta(act, FakeLLM(data={**EXTRACTED, "owner": "Ravi"}), settings)
    assert (task.owner_aad_id, task.owner_name) == ("aad-ravi", "Ravi Kumar")
    assert task.created_by_aad_id == "aad-priya"


async def test_capture_owner_from_mention_without_aad_uses_known_person(db, settings):
    repo.upsert_person("aad-ravi", "Ravi Kumar", teams_id="29:ravi")
    act = activity(
        text="<at>Ravi</at> will share it by 5pm",
        entities=[{"type": "mention", "text": "<at>Ravi</at>", "mentioned": {"id": "29:ravi", "name": "Ravi Kumar"}}],
    )
    task = await capture_eta(act, FakeLLM(data={**EXTRACTED, "owner": "Ravi"}), settings)
    assert task.owner_aad_id == "aad-ravi"


async def test_capture_owner_by_known_name_or_unknown(db, settings):
    repo.upsert_person("aad-ravi", "Ravi Kumar")
    t1 = await capture_eta(activity(id="1"), FakeLLM(data={**EXTRACTED, "owner": "Ravi"}), settings)
    assert t1.owner_aad_id == "aad-ravi"
    t2 = await capture_eta(activity(id="2"), FakeLLM(data={**EXTRACTED, "owner": "Sam"}), settings)
    assert (t2.owner_aad_id, t2.owner_name) == (None, "Sam")


async def test_ack_text(db, settings):
    task = await capture_eta(activity(), FakeLLM(data=EXTRACTED), settings)
    now = datetime(2026, 11, 26, 8, 30)
    text = ack_text(task, "aad-priya", settings, now)
    assert text == (
        f"📌 Noted: **Share the build** by today 5:00 PM (task #{task.id}). Reply **done** when it's finished."
    )
    assert ack_text(task, "aad-someone-else", settings, now).startswith("📌 Noted for Priya Shah:")


def test_remember_thread_reply_uses_base_id(db):
    remember(activity(conversation={"id": f"{CHANNEL};messageid=111", "conversationType": "channel"}))
    assert repo.get_conversation(CHANNEL) is not None
    assert repo.get_conversation(f"{CHANNEL};messageid=111") is None


async def test_capture_and_ack_modes(db):
    from pa_agent.bot.handlers import _capture_and_ack
    from tests.fakes import FakeContext

    llm = FakeLLM(data=EXTRACTED)
    ctx = FakeContext(activity(id="10"))
    await _capture_and_ack(ctx, llm, Settings(_env_file=None), addressed=False)
    [(kind, text)] = ctx.sent
    assert kind == "send" and "Share the build" in text  # channel: lands in the thread

    chat = {"id": "19:chat@thread.v2", "conversationType": "groupChat"}
    ctx = FakeContext(activity(id="11", conversation=chat))
    await _capture_and_ack(ctx, llm, Settings(_env_file=None), addressed=False)
    assert [k for k, _ in ctx.sent] == ["reply"]  # group chat: quote the message

    ctx = FakeContext(activity(id="12"))
    await _capture_and_ack(ctx, llm, Settings(_env_file=None, ETA_ACK="off"), addressed=False)
    assert ctx.sent == []  # silent capture
    assert len(repo.open_tasks_for("aad-priya")) == 3

    ctx = FakeContext(activity(id="13"))
    await _capture_and_ack(ctx, FakeLLM(data={"is_commitment": False}), Settings(_env_file=None), addressed=True)
    assert "didn't catch that" in ctx.sent[0][1]


def test_plain_text_drops_only_the_bot_mention():
    act = activity(
        text="<at>PA Agent</at> assign UI fixes to <at>Ravi Kumar</at> by Friday",
        entities=[
            {"type": "mention", "text": "<at>PA Agent</at>", "mentioned": {"id": "28:bot", "name": "PA Agent"}},
            {"type": "mention", "text": "<at>Ravi Kumar</at>", "mentioned": {"id": "29:ravi", "name": "Ravi Kumar"}},
        ],
    )
    assert plain_text(act) == "assign UI fixes to Ravi Kumar by Friday"
