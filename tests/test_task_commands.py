from datetime import datetime

import pytest
from microsoft_teams.api import MessageActivity

from pa_agent.bot.commands import parse_command
from pa_agent.bot.handlers import handle_done
from pa_agent.bot.task_commands import complete_by_id, complete_in_context, my_tasks_text, parse_done
from pa_agent.config import Settings
from pa_agent.db import Task, TaskStatus, repo

CHANNEL = "19:general@thread.tacv2"
NOW = datetime(2026, 11, 26, 8, 30)  # Thu 14:00 IST


@pytest.fixture
def settings():
    return Settings(_env_file=None, PA_ADMIN_IDS="aad-admin")


def add(title, owner="aad-ravi", conv=CHANNEL, thread="100", due=datetime(2026, 11, 26, 11, 30), **kw):
    return repo.add_task(
        Task(title=title, owner_aad_id=owner, owner_name="Ravi Kumar", conversation_id=conv, thread_id=thread,
             due_at=due, **kw)
    )


@pytest.mark.parametrize(
    "text,expected",
    [
        ("done", (True, None)),
        ("Done!", (True, None)),
        ("done 12", (True, 12)),
        ("done #12", (True, 12)),
        ("completed ✅", (True, None)),
        ("it's done 👍", (True, None)),
        ("all done.", (True, None)),
        ("done with lunch", (False, None)),
        ("is it done?", (False, None)),
        ("", (False, None)),
    ],
)
def test_parse_done(text, expected):
    assert parse_done(text) == expected


def test_parse_task_commands():
    assert parse_command("done 12").name == "done"
    assert parse_command("mytasks").name == "mytasks"
    assert parse_command("tasks").name == "tasks"  # "tasks" alone lists mine; "tasks @Ravi" lists Ravi's
    assert parse_command("tasks @Ravi").args == "@Ravi"
    assert parse_command("reschedule 12 Monday").name == "reschedule"
    assert parse_command("cancel #12").args == "#12"
    assert parse_command("My tasks please").name == "mytasks"


def test_complete_by_id_permissions(db, settings):
    t = add("Share the build", created_by_aad_id="aad-priya")
    assert "can't find" in complete_by_id(999, "aad-ravi", settings)
    assert "belongs to Ravi Kumar" in complete_by_id(t.id, "aad-stranger", settings)
    assert "belongs to" in complete_by_id(t.id, None, settings)
    assert complete_by_id(t.id, "aad-ravi", settings).startswith(f"✅ Closed #{t.id}")
    assert repo.get_task(t.id).status == TaskStatus.DONE
    assert repo.get_task(t.id).completed_at is not None
    assert "already done" in complete_by_id(t.id, "aad-ravi", settings)

    # the creator and admins may close someone else's task too
    assert complete_by_id(add("A", created_by_aad_id="aad-priya").id, "aad-priya", settings).startswith("✅")
    assert complete_by_id(add("B").id, "aad-admin", settings).startswith("✅")


def test_complete_in_context(db, settings):
    t1 = add("Share the build", thread="100")
    add("Other thread", thread="200")
    add("Other chat", conv="19:chat@thread.v2", thread=None)

    assert complete_in_context("aad-ravi", settings, conversation_id=CHANNEL, thread_id="300") is None
    assert complete_in_context("aad-nobody", settings, conversation_id=CHANNEL) is None
    assert complete_in_context(None, settings) is None

    # two open tasks in the channel -> ask which
    reply = complete_in_context("aad-ravi", settings, conversation_id=CHANNEL, now=NOW)
    assert "2 open tasks here" in reply and "done <id>" in reply

    # exactly one in the thread -> close it
    reply = complete_in_context("aad-ravi", settings, conversation_id=CHANNEL, thread_id="100")
    assert reply.startswith(f"✅ Closed #{t1.id}")


def test_my_tasks_text(db, settings):
    assert my_tasks_text("aad-ravi", settings) == "You have no open tasks. 🎉"
    assert my_tasks_text(None, settings) == "You have no open tasks. 🎉"
    t1 = add("Share the build", due=datetime(2026, 11, 26, 7, 0))  # 12:30 IST, overdue
    t2 = add("No ETA task", due=None)
    t3 = add("Art pass", due=datetime(2026, 11, 27, 13, 0))
    text = my_tasks_text("aad-ravi", settings, NOW)
    assert text.startswith("**Your open tasks (3)**")
    assert f"**#{t1.id}** Share the build: due today 12:30 PM ⚠️ overdue" in text
    assert f"**#{t3.id}** Art pass: due tomorrow 6:30 PM" in text
    assert f"**#{t2.id}** No ETA task: no ETA" in text
    assert text.index(f"#{t3.id}") < text.index(f"#{t2.id}")  # tasks without an ETA sort last


def _msg(text, conv=CHANNEL, ctype="channel", **kw):
    data = {
        "type": "message",
        "id": "1764146000000",
        "text": text,
        "from": {"id": "29:ravi", "name": "Ravi Kumar", "aadObjectId": "aad-ravi"},
        "recipient": {"id": "28:bot", "name": "PA Agent"},
        "conversation": {"id": conv, "conversationType": ctype},
        **kw,
    }
    return MessageActivity.model_validate(data)


def test_handle_done_thread_reply(db, settings):
    t = add("Share the build", thread="100")
    act = _msg("done", conv=f"{CHANNEL};messageid=100")
    assert handle_done(act, "done", settings, addressed=False).startswith(f"✅ Closed #{t.id}")


def test_handle_done_silent_when_unaddressed_and_nothing_to_close(db, settings):
    act = _msg("done", conv=f"{CHANNEL};messageid=100")
    assert handle_done(act, "done", settings, addressed=False) is None
    assert "no open tasks here" in handle_done(act, "done", settings, addressed=True)
    assert "done <id>" in handle_done(act, "done the build", settings, addressed=True)


def test_handle_done_in_personal_chat_uses_all_tasks(db, settings):
    t = add("Share the build")
    act = _msg("done", conv="a:dm", ctype="personal")
    assert handle_done(act, "done", settings, addressed=True).startswith(f"✅ Closed #{t.id}")


def test_cancel(db, settings):
    from pa_agent.bot.task_commands import cancel_by_id

    t = add("Share the build", created_by_aad_id="aad-priya")
    assert "which task" in cancel_by_id("", "aad-ravi", settings)
    assert "can't find task #999" in cancel_by_id("999", "aad-ravi", settings)
    assert "can cancel it" in cancel_by_id(str(t.id), "aad-stranger", settings)
    assert cancel_by_id(f"#{t.id}", "aad-priya", settings) == f"🗑️ Cancelled #{t.id}: **Share the build**."
    assert repo.get_task(t.id).status == TaskStatus.CANCELLED
    assert "already cancelled" in cancel_by_id(str(t.id), "aad-ravi", settings)
    assert repo.open_tasks_for("aad-ravi") == []


async def test_reschedule(db, settings):
    from pa_agent.bot.task_commands import RESCHEDULE_USAGE, reschedule
    from tests.fakes import FakeLLM

    t = add("Share the build")
    monday = FakeLLM(data={"due_at_local_iso": "2026-11-30T12:00:00"})
    assert await reschedule("Monday", "aad-ravi", monday, settings, NOW) == RESCHEDULE_USAGE
    assert "can reschedule it" in await reschedule(f"{t.id} Monday", "aad-stranger", monday, settings, NOW)
    assert "isn't configured" in await reschedule(f"{t.id} Monday", "aad-ravi", None, settings, NOW)
    bad = FakeLLM(data={"due_at_local_iso": None})
    assert "couldn't work out the deadline \"someday\"" in await reschedule(f"{t.id} someday", "aad-ravi", bad, settings, NOW)

    reply = await reschedule(f"#{t.id} to Monday noon", "aad-ravi", monday, settings, NOW)
    assert reply == f"🗓️ Moved #{t.id} **Share the build** to Mon 30 Nov 12:00 PM."
    assert '"""Monday noon"""' in monday.calls[-1][1]
    assert repo.get_task(t.id).due_at == datetime(2026, 11, 30, 6, 30)


def test_tasks_of_text(db, settings):
    from pa_agent.bot.task_commands import tasks_of_text

    assert tasks_of_text("aad-ravi", "Ravi Kumar", settings) == "Ravi Kumar has no open tasks."
    t = add("Share the build")
    text = tasks_of_text("aad-ravi", "Ravi Kumar", settings, NOW)
    assert text.startswith("**Ravi Kumar's open tasks (1)**") and f"**#{t.id}** Share the build" in text
