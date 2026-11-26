import copy
from datetime import datetime, time

import pytest
from microsoft_teams.api import MessageActivity

from pa_agent.bot.activity import mentioned_accounts, plain_text
from pa_agent.calls.commands import (
    ADDCALL_USAGE,
    CallSpec,
    add_call,
    list_calls,
    parse_addcall,
    parse_clock,
    remove_call,
)
from pa_agent.calls.reminders import brief_text, call_reminder_sweep, is_due
from pa_agent.config import Settings
from pa_agent.db import ClientCall, Task, TaskStatus, repo
from tests.fakes import FakeApp

CHANNEL = "19:acme@thread.tacv2"
# Tue 1 Dec 2026. 16:00 IST = 10:30 UTC.
TUE_1530 = datetime(2026, 12, 1, 10, 0)  # 15:30 IST, reminder time for a 4pm call
TUE_1545 = datetime(2026, 12, 1, 10, 15)
TUE_1600 = datetime(2026, 12, 1, 10, 30)

RAVI_MENTION = {
    "type": "mention",
    "text": "<at>Ravi Kumar</at>",
    "mentioned": {"id": "29:ravi", "name": "Ravi Kumar", "aadObjectId": "aad-ravi"},
}
BASE = {
    "type": "message",
    "id": "1",
    "text": "<at>PA Agent</at> addcall Acme weekly sync every Tuesday 4pm with <at>Ravi Kumar</at>",
    "from": {"id": "29:priya", "name": "Priya Shah", "aadObjectId": "aad-priya"},
    "recipient": {"id": "28:bot", "name": "PA Agent"},
    "conversation": {"id": CHANNEL, "conversationType": "channel"},
    "entities": [
        {"type": "mention", "text": "<at>PA Agent</at>", "mentioned": {"id": "28:bot", "name": "PA Agent"}},
        RAVI_MENTION,
    ],
}


def activity(**overrides) -> MessageActivity:
    data = copy.deepcopy(BASE)
    data.update(overrides)
    return MessageActivity.model_validate(data)


@pytest.fixture
def settings():
    return Settings(_env_file=None, PA_ADMIN_IDS="aad-admin")


@pytest.fixture
def people(db):
    for aad, name, dm in [("aad-priya", "Priya Shah", "a:dm-priya"), ("aad-ravi", "Ravi Kumar", "a:dm-ravi"),
                          ("aad-sam", "Sam Lee", None)]:
        repo.upsert_person(aad, name, personal_conversation_id=dm)
    repo.upsert_conversation(CHANNEL, "channel", name="Acme", service_url="https://smba/in/")


@pytest.mark.parametrize(
    "text,expected",
    [("4pm", time(16)), ("4:30 PM", time(16, 30)), ("16:00", time(16)), ("9.30am", time(9, 30)),
     ("12pm", time(12)), ("12am", time(0)), ("4", time(16)), ("10", time(10)),
     ("13pm", None), ("4:75pm", None), ("25", None)],
)
def test_parse_clock(text, expected):
    assert parse_clock(text) == expected


def test_parse_addcall():
    assert parse_addcall("addcall Acme weekly sync every Tuesday 4pm with @Ravi, Priya") == CallSpec(
        "Acme weekly sync", 1, time(16), "@Ravi, Priya"
    )
    assert parse_addcall("addcall Beta every fri at 11:30am") == CallSpec("Beta", 4, time(11, 30), "")
    for bad in ["addcall Acme", "addcall Acme every someday 4pm", "addcall every Tuesday 4pm", "addcall X every mon 99"]:
        assert parse_addcall(bad) is None


def _add(act, settings):
    return add_call(plain_text(act), act, mentioned_accounts(act), settings)


def test_add_call_in_channel(people, settings):
    reply = _add(activity(), settings)
    [call] = repo.active_calls()
    assert (call.name, call.weekday, call.start_time) == ("Acme weekly sync", 1, time(16))
    assert call.conversation_id == CHANNEL and call.remind_minutes_before == 30
    assert call.recipients == ["aad-priya", "aad-ravi"]
    assert reply == (
        f"📞 Added call **#{call.id} Acme weekly sync**: every Tuesday at 4:00 PM. "
        "I'll DM you and Ravi Kumar 30 min before, with open items from this chat."
    )


def test_add_call_by_name_from_dm_and_warns_about_unreachable(people, settings):
    act = activity(text="addcall Beta review every Friday 11am with Ravi and Sam", entities=[],
                   conversation={"id": "a:dm-priya", "conversationType": "personal"})
    reply = _add(act, Settings(_env_file=None, CALL_REMIND_MINUTES=15))
    [call] = repo.active_calls()
    assert call.conversation_id == "" and call.recipients == ["aad-priya", "aad-ravi", "aad-sam"]
    assert "I'll DM you, Ravi Kumar and Sam Lee 15 min before, with their open tasks." in reply
    assert "I can't DM Sam Lee yet" in reply


def test_add_call_errors(people, settings):
    assert _add(activity(text="addcall something"), settings) == ADDCALL_USAGE
    act = activity(text="addcall X every Monday 4pm with Nobody", entities=[])
    assert "don't know \"Nobody\"" in _add(act, settings)
    assert repo.active_calls() == []


def test_list_and_remove_calls(people, settings):
    assert list_calls(settings).startswith("No client calls set up yet.")
    _add(activity(), settings)
    [call] = repo.active_calls()
    listing = list_calls(settings)
    assert f"**#{call.id} Acme weekly sync**: Tuesday 4:00 PM · reminds Priya Shah, Ravi Kumar · tasks from Acme" in listing

    assert "which call" in remove_call("", "aad-priya", settings)
    assert "can't find call #99" in remove_call("99", "aad-priya", settings)
    assert "Only whoever added" in remove_call(str(call.id), "aad-ravi", settings)
    assert remove_call(f"#{call.id}", "aad-admin", settings) == f"🗑️ Removed call #{call.id} **Acme weekly sync**."
    assert repo.active_calls() == []


def _call(**kw):
    base = dict(name="Acme sync", weekday=1, start_time=time(16), remind_minutes_before=30,
                created_by_aad_id="aad-priya", attendee_aad_ids="aad-ravi,aad-sam", conversation_id=CHANNEL)
    base.update(kw)
    return repo.add_call(ClientCall(**base))


def test_is_due_window(people, settings):
    call = _call()
    assert not is_due(call, datetime(2026, 12, 1, 9, 59), settings)  # 15:29
    assert is_due(call, TUE_1530, settings)
    assert is_due(call, TUE_1545, settings)  # catches up after a restart
    assert not is_due(call, TUE_1600, settings)  # call already started
    assert not is_due(call, datetime(2026, 12, 2, 10, 0), settings)  # Wednesday
    repo.mark_call_reminded(call.id, TUE_1530)
    assert not is_due(repo.get_call(call.id), TUE_1545, settings)
    assert is_due(repo.get_call(call.id), datetime(2026, 12, 8, 10, 0), settings)  # next week


def _task(title, **kw):
    base = dict(owner_aad_id="aad-ravi", owner_name="Ravi Kumar", conversation_id=CHANNEL)
    base.update(kw)
    return repo.add_task(Task(title=title, **base))


def test_brief_text(people, settings):
    call = _call()
    t1 = _task("Share the build", due_at=datetime(2026, 12, 1, 9, 0))  # 14:30 IST, overdue
    t2 = _task("Art pass", due_at=datetime(2026, 12, 3, 13, 0))
    _task("Other project", conversation_id="19:other@thread.v2")
    done = _task("Fix login")
    repo.set_task_status(done.id, TaskStatus.DONE, at=datetime(2026, 11, 28, 10, 0))
    old = _task("Ancient")
    repo.set_task_status(old.id, TaskStatus.DONE, at=datetime(2026, 11, 1, 10, 0))

    text = brief_text(call, TUE_1530, settings)
    assert text.startswith("📞 **Acme sync** at 4:00 PM (in 30 min)")
    assert "**Open items (2)**" in text
    assert f"**#{t1.id}** Share the build (Ravi Kumar): due today 2:30 PM ⚠️ overdue" in text
    assert f"**#{t2.id}** Art pass (Ravi Kumar): due Thu 3 Dec 6:30 PM" in text
    assert "Other project" not in text
    assert f"**Closed since last call (1)**\n\n- **#{done.id}** Fix login" in text  # last 7 days only
    assert "Ancient" not in text


def test_brief_without_linked_chat_uses_attendees_tasks(people, settings):
    call = _call(conversation_id="", attendee_aad_ids="aad-ravi")
    _task("Ravi's task", conversation_id="19:other@thread.v2")
    _task("Sam's task", owner_aad_id="aad-sam", owner_name="Sam Lee")
    text = brief_text(call, TUE_1530, settings)
    assert "Ravi's task" in text and "Sam's task" not in text


def test_brief_with_nothing_open(people, settings):
    assert "No open items. 🎉" in brief_text(_call(), TUE_1530, settings)


async def test_call_reminder_sweep(people, settings):
    call = _call()
    _task("Share the build")
    app = FakeApp(fail_for={"a:dm-ravi"})

    assert await call_reminder_sweep(app, settings, datetime(2026, 12, 1, 9, 0)) == 0  # too early
    assert await call_reminder_sweep(app, settings, TUE_1530) == 1
    [msg] = app.sent
    assert msg["conv"] == "a:dm-priya" and "Share the build" in msg["text"]  # Ravi's DM failed, Sam unreachable
    assert repo.get_call(call.id).last_reminded_at == TUE_1530

    assert await call_reminder_sweep(app, settings, TUE_1545) == 0  # once per day
    repo.deactivate_call(call.id)
    assert await call_reminder_sweep(FakeApp(), settings, datetime(2026, 12, 8, 10, 0)) == 0
