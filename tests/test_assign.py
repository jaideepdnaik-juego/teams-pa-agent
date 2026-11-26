import copy
from datetime import datetime

import pytest
from microsoft_teams.api import Account, MessageActivity

from pa_agent.bot.activity import mentioned_accounts, plain_text
from pa_agent.bot.assign import USAGE, AssignRequest, assign_task, parse_assign
from pa_agent.bot.people import PersonRef, enrich_mentions, resolve_person
from pa_agent.config import Settings
from pa_agent.db import TaskSource, repo
from tests.fakes import FakeLLM

CHANNEL = "19:general@thread.tacv2"
FRIDAY_EOD = {"due_at_local_iso": "2026-11-27T18:30:00"}
PRIYA = Account(id="29:priya", name="Priya Shah", aad_object_id="aad-priya")

RAVI_MENTION = {
    "type": "mention",
    "text": "<at>Ravi Kumar</at>",
    "mentioned": {"id": "29:ravi", "name": "Ravi Kumar", "aadObjectId": "aad-ravi"},
}
BOT_MENTION = {"type": "mention", "text": "<at>PA Agent</at>", "mentioned": {"id": "28:bot", "name": "PA Agent"}}

BASE = {
    "type": "message",
    "id": "1764145800000",
    "timestamp": "2026-11-26T08:30:00.000Z",  # Thu 14:00 IST
    "text": "<at>PA Agent</at> assign UI fixes to <at>Ravi Kumar</at> by Friday",
    "from": {"id": "29:priya", "name": "Priya Shah", "aadObjectId": "aad-priya"},
    "recipient": {"id": "28:bot", "name": "PA Agent"},
    "conversation": {"id": f"{CHANNEL};messageid=100", "conversationType": "channel"},
    "entities": [BOT_MENTION, RAVI_MENTION],
}


def activity(**overrides) -> MessageActivity:
    data = copy.deepcopy(BASE)
    data.update(overrides)
    return MessageActivity.model_validate(data)


DM_FROM_PRIYA = dict(conversation={"id": "a:dm-priya", "conversationType": "personal"}, entities=[])


@pytest.fixture
def settings():
    return Settings(_env_file=None)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("assign UI fixes to Ravi by Friday", AssignRequest("UI fixes", "Ravi", "Friday")),
        ("assign UI fixes to Ravi Kumar", AssignRequest("UI fixes", "Ravi Kumar", None)),
        ("Assign move build to staging to Ravi before tomorrow 3pm.",
         AssignRequest("move build to staging", "Ravi", "tomorrow 3pm")),
        ("assign  the art pass\n to me due EOD", AssignRequest("the art pass", "me", "EOD")),
        ("assign: \"QA sweep\" to @Ravi by 5", AssignRequest("QA sweep", "@Ravi", "5")),
    ],
)
def test_parse_assign(text, expected):
    assert parse_assign(text) == expected


@pytest.mark.parametrize("text", ["assign", "assign UI fixes", "assign to Ravi", "please assign it"])
def test_parse_assign_rejects(text):
    assert parse_assign(text) is None


def test_resolve_person(db):
    ravi = Account(id="29:ravi", name="Ravi Kumar", aad_object_id="aad-ravi")
    assert resolve_person("me", PRIYA, []) == PersonRef("aad-priya", "Priya Shah")
    assert resolve_person("Ravi Kumar", PRIYA, [ravi]) == PersonRef("aad-ravi", "Ravi Kumar")
    assert resolve_person("@Ravi", PRIYA, [ravi]) == PersonRef("aad-ravi", "Ravi Kumar")

    no_aad = Account(id="29:sam", name="Sam Lee")
    assert "couldn't look up Sam Lee" in resolve_person("Sam Lee", PRIYA, [no_aad])

    assert "don't know \"Ravi\"" in resolve_person("Ravi", PRIYA, [])
    repo.upsert_person("aad-ravi", "Ravi Kumar")
    assert resolve_person("ravi", PRIYA, []) == PersonRef("aad-ravi", "Ravi Kumar")
    repo.upsert_person("aad-ravi-s", "Ravi S")
    assert "several people matching \"Ravi\" (Ravi Kumar, Ravi S)" in resolve_person("Ravi", PRIYA, [])
    assert resolve_person("Ravi S", PRIYA, []) == PersonRef("aad-ravi-s", "Ravi S")  # exact name wins


async def test_enrich_mentions(db):
    calls = []

    async def lookup(member_id):
        calls.append(member_id)
        return Account(id=member_id, name="Sam Lee", aad_object_id="aad-sam") if member_id == "29:sam" else None

    repo.upsert_person("aad-ravi", "Ravi Kumar", teams_id="29:ravi")
    accounts = [Account(id="29:ravi", name="Ravi Kumar"), Account(id="29:sam", name="Sam Lee"),
                Account(id="29:ghost", name="Ghost")]
    out = await enrich_mentions(accounts, lookup)
    assert [a.aad_object_id for a in out] == ["aad-ravi", "aad-sam", None]
    assert calls == ["29:sam", "29:ghost"]  # known people aren't looked up again
    assert repo.get_person("aad-sam").teams_id == "29:sam"  # remembered for later mentions/DMs

    async def boom(_):
        raise RuntimeError("403")

    [ghost] = await enrich_mentions([Account(id="29:ghost", name="Ghost")], boom)
    assert ghost.aad_object_id is None


async def _assign(act, llm=None, settings=None):
    return await assign_task(
        plain_text(act), act, mentioned_accounts(act), llm or FakeLLM(data=FRIDAY_EOD),
        settings or Settings(_env_file=None),
    )


async def test_assign_in_channel_mentions_assignee(db):
    repo.upsert_person("aad-ravi", "Ravi Kumar", teams_id="29:ravi")
    llm = FakeLLM(data=FRIDAY_EOD)
    out = await _assign(activity(), llm)

    t = out.task
    assert (t.title, t.owner_aad_id, t.owner_name) == ("UI fixes", "aad-ravi", "Ravi Kumar")
    assert t.created_by_aad_id == "aad-priya" and t.source == TaskSource.ASSIGNED
    assert (t.conversation_id, t.thread_id) == (CHANNEL, "100")
    assert t.due_at == datetime(2026, 11, 27, 13, 0)
    assert '"""Friday"""' in llm.calls[0][1]

    assert out.dm is None  # the @mention is the notification
    assert out.reply.text == (
        f"📌 Assigned to <at>Ravi Kumar</at>: **UI fixes**, due tomorrow 6:30 PM (task #{t.id}). "
        f"Reply **done {t.id}** when it's finished."
    )
    assert out.reply.entities[0].mentioned.id == "29:ravi"


async def test_assign_without_deadline_skips_model(db):
    llm = FakeLLM(data=FRIDAY_EOD)
    out = await _assign(activity(text="assign UI fixes to <at>Ravi Kumar</at>"), llm)
    assert out.task.due_at is None and llm.calls == []
    assert "no deadline" in out.reply.text


async def test_assign_to_self(db):
    out = await _assign(activity(text="assign art pass to me by Friday", entities=[]))
    assert out.task.owner_aad_id == "aad-priya"
    assert out.reply.startswith("📌 Added to your tasks: **art pass**")


async def test_assign_from_dm_notifies_assignee_privately(db):
    repo.upsert_person("aad-ravi", "Ravi Kumar", personal_conversation_id="a:dm-ravi")
    out = await _assign(activity(text="assign UI fixes to Ravi by Friday", **DM_FROM_PRIYA))
    t = out.task
    assert t.conversation_id is None and t.thread_id is None
    assert out.reply.endswith("I've let them know.")
    conv, text = out.dm
    assert conv == "a:dm-ravi"
    assert text == (f"📋 Priya Shah assigned you **UI fixes**, due tomorrow 6:30 PM (task #{t.id}). "
                    f"Reply **done {t.id}** when it's finished.")


async def test_assign_from_dm_warns_when_assignee_unreachable(db):
    repo.upsert_person("aad-ravi", "Ravi Kumar")  # known, but never DMed the bot
    out = await _assign(activity(text="assign UI fixes to Ravi", **DM_FROM_PRIYA))
    assert out.dm is None and out.task is not None
    assert "hasn't chatted with me yet" in out.reply


async def test_assign_errors(db):
    assert (await _assign(activity(text="assign UI fixes"))).reply == USAGE
    out = await _assign(activity(text="assign UI fixes to Nobody by Friday", entities=[]))
    assert "don't know \"Nobody\"" in out.reply and out.task is None

    out = await _assign(activity(), FakeLLM(data={"due_at_local_iso": None}))
    assert "couldn't work out the deadline \"Friday\"" in out.reply and out.task is None

    out = await assign_task("assign UI fixes to Ravi Kumar by Friday", activity(),
                            mentioned_accounts(activity()), None, Settings(_env_file=None))
    assert "Claude isn't configured" in out.reply
    assert repo.open_tasks_for("aad-ravi") == []
