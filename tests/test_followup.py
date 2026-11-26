from datetime import datetime, time

import pytest

from pa_agent.config import Settings
from pa_agent.db import Task, TaskStatus, repo
from pa_agent.eta.followup import eod_sweep
from pa_agent.scheduler import build_scheduler
from tests.fakes import FakeApp

CHANNEL = "19:general@thread.tacv2"
GROUP = "19:chat@thread.v2"
NOW = datetime(2026, 11, 26, 13, 0)  # Thu 18:30 IST
DUE_5PM = datetime(2026, 11, 26, 11, 30)


@pytest.fixture
def settings():
    return Settings(_env_file=None, PA_ADMIN_IDS="aad-admin,aad-missing")


@pytest.fixture
def people(db):
    repo.upsert_conversation(CHANNEL, "channel", service_url="https://smba/in/")
    repo.upsert_conversation(GROUP, "groupChat", service_url="https://smba/in/")
    repo.upsert_conversation("a:dm-ravi", "personal", service_url="https://smba/in/")
    repo.upsert_person("aad-ravi", "Ravi Kumar", teams_id="29:ravi", personal_conversation_id="a:dm-ravi")
    repo.upsert_person("aad-priya", "Priya Shah", teams_id="29:priya")  # never DMed the bot
    repo.upsert_person("aad-admin", "Asha Admin", personal_conversation_id="a:dm-admin")


def add(title, owner="aad-ravi", name="Ravi Kumar", conv=CHANNEL, thread="100", due=DUE_5PM, **kw):
    return repo.add_task(
        Task(title=title, owner_aad_id=owner, owner_name=name, conversation_id=conv, thread_id=thread,
             due_at=due, **kw)
    )


def by_conv(app):
    return {m["conv"]: m for m in app.sent}


async def test_sweep_dms_owner_with_personal_chat(people, settings):
    t1 = add("Share the build")
    t2 = add("Fix login bug", due=datetime(2026, 11, 26, 6, 0))
    add("Not due yet", due=datetime(2026, 11, 27, 13, 0))
    add("Closed", status=TaskStatus.DONE)

    app = FakeApp()
    report = await eod_sweep(app, settings, NOW)

    dm = by_conv(app)["a:dm-ravi"]
    assert dm["kind"] == "send" and dm["service_url"] == "https://smba/in/"
    assert dm["text"].startswith("⏰ Hi Ravi, these are past the ETA:")
    assert f"**#{t1.id}** Share the build: due today 5:00 PM" in dm["text"]
    assert f"**#{t2.id}** Fix login bug" in dm["text"]
    assert "Not due yet" not in dm["text"] and "Closed" not in dm["text"]
    assert repo.get_task(t1.id).followups_sent == 1
    assert repo.get_task(t1.id).last_followup_at == NOW
    assert report.overdue == 2 and report.nudged_dm == 2 and report.nudged_in_chat == 0


async def test_sweep_mentions_owner_in_thread_without_dm(people, settings):
    t = add("Art pass", owner="aad-priya", name="Priya Shah", thread="100")
    app = FakeApp()
    report = await eod_sweep(app, settings, NOW)

    msg = by_conv(app)[CHANNEL]
    assert msg["kind"] == "reply" and msg["thread"] == "100"
    assert "<at>Priya Shah</at>, past the ETA:" in msg["text"]
    assert f"**#{t.id}** Art pass" in msg["text"]
    [mention] = msg["activity"].entities
    assert mention.mentioned.id == "29:priya"
    assert report.nudged_in_chat == 1


async def test_sweep_group_chat_unknown_owner_and_grouping(people, settings):
    add("Send invoice", owner=None, name="Sam", conv=GROUP, thread=None)
    add("QA pass", owner="aad-priya", name="Priya Shah", conv=GROUP, thread=None)
    app = FakeApp()
    await eod_sweep(app, settings, NOW)

    [msg] = [m for m in app.sent if m["conv"] == GROUP]  # one message for the whole chat
    assert msg["kind"] == "send"
    assert "**Sam**, past the ETA" in msg["text"] and "<at>Priya Shah</at>" in msg["text"]


async def test_sweep_falls_back_to_chat_when_dm_fails(people, settings):
    add("Share the build")
    app = FakeApp(fail_for={"a:dm-ravi"})
    report = await eod_sweep(app, settings, NOW)
    assert by_conv(app)[CHANNEL]["text"].count("<at>Ravi Kumar</at>") == 1
    assert report.nudged_dm == 0 and report.nudged_in_chat == 1


async def test_sweep_does_not_nudge_twice_a_day(people, settings):
    t = add("Share the build")
    await eod_sweep(FakeApp(), settings, NOW)
    app = FakeApp()
    report = await eod_sweep(app, settings, NOW)
    assert "a:dm-ravi" not in by_conv(app)
    assert report.skipped_already_nudged_today == 1
    assert repo.get_task(t.id).followups_sent == 1

    # next working day it nudges again
    await eod_sweep(FakeApp(), settings, datetime(2026, 11, 27, 13, 0))
    assert repo.get_task(t.id).followups_sent == 2


async def test_sweep_failure_is_counted_not_raised(people, settings):
    add("Art pass", owner="aad-priya", name="Priya Shah")
    report = await eod_sweep(FakeApp(fail_for={CHANNEL}), settings, NOW)
    assert report.failed == 1 and report.nudged_in_chat == 0


async def test_admin_summary(people, settings):
    t1 = add("Share the build")
    add("Art pass", owner="aad-priya", name="Priya Shah")
    add("Tomorrow", due=datetime(2026, 11, 27, 13, 0))
    done = add("Finished today")
    repo.set_task_status(done.id, TaskStatus.DONE, at=datetime(2026, 11, 26, 9, 0))

    app = FakeApp()
    report = await eod_sweep(app, settings, NOW)

    summary = by_conv(app)["a:dm-admin"]["text"]
    assert summary.startswith("📋 **EOD summary**: Thu 26 Nov")
    assert "**Overdue (2)**" in summary
    assert f"**#{t1.id}** Share the build (Ravi Kumar): due today 5:00 PM, nudged 1×" in summary
    assert "**Closed today:** 1" in summary and "**Open, due later:** 1" in summary
    assert report.admins_notified == 1 and report.admins_unreachable == ["aad-missing"]


async def test_admin_summary_when_nothing_overdue(people, settings):
    app = FakeApp()
    await eod_sweep(app, settings, NOW)
    assert "Nothing overdue 🎉" in by_conv(app)["a:dm-admin"]["text"]


def test_scheduler_runs_sweep_at_eod_on_workdays():
    settings = Settings(_env_file=None, EOD_TIME="19:15", WORKDAYS="mon-fri")
    sched = build_scheduler(FakeApp(), settings)
    job = sched.get_job("eod-sweep")
    assert {j.id for j in sched.get_jobs()} == {"eod-sweep", "call-reminders"}
    # From Fri 27 Nov 20:00 IST the next run is Mon 30 Nov 19:15 IST.
    nxt = job.trigger.get_next_fire_time(None, datetime(2026, 11, 27, 20, 0, tzinfo=settings.tz))
    assert nxt.date().isoformat() == "2026-11-30" and nxt.time() == time(19, 15)
    assert str(nxt.tzinfo) == "Asia/Kolkata"
