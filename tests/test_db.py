from datetime import datetime, timedelta

from pa_agent.db import Task, TaskStatus
from pa_agent.db import repo


def test_person_and_conversation_upsert(db):
    repo.upsert_person("aad-1", "Ravi Kumar", teams_id="29:x")
    repo.upsert_person("aad-1", personal_conversation_id="a:dm")
    p = repo.get_person("aad-1")
    assert p.name == "Ravi Kumar" and p.teams_id == "29:x" and p.personal_conversation_id == "a:dm"
    assert [x.aad_id for x in repo.find_people_by_name("ravi")] == ["aad-1"]

    c = repo.upsert_conversation("19:abc", "channel", name="General", team_id="t1")
    assert c.track_etas and c.team_id == "t1"


def test_due_tasks_and_status(db):
    now = datetime(2026, 11, 26, 12, 0)
    t1 = repo.add_task(Task(title="Share build", owner_aad_id="aad-1", due_at=now - timedelta(hours=1)))
    repo.add_task(Task(title="Later", owner_aad_id="aad-1", due_at=now + timedelta(days=1)))
    repo.add_task(Task(title="No ETA", owner_aad_id="aad-1"))

    due = repo.open_tasks_due_before(now)
    assert [t.title for t in due] == ["Share build"]

    repo.record_followup(t1.id)
    repo.set_task_status(t1.id, TaskStatus.DONE)
    assert repo.open_tasks_due_before(now) == []
    assert len(repo.open_tasks_for("aad-1")) == 2
