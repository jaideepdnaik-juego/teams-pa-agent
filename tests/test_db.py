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


def test_init_db_adds_missing_columns_to_old_tables(tmp_path):
    import sqlite3

    from pa_agent.db import init_db

    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    # The task table as the first release created it: no thread_id column.
    con.execute(
        "CREATE TABLE task (id INTEGER PRIMARY KEY, title VARCHAR NOT NULL, owner_aad_id VARCHAR, owner_name VARCHAR,"
        " created_by_aad_id VARCHAR, conversation_id VARCHAR, source_message_id VARCHAR, source VARCHAR,"
        " due_at DATETIME, status VARCHAR, followups_sent INTEGER, last_followup_at DATETIME,"
        " created_at DATETIME, completed_at DATETIME)"
    )
    con.execute(
        "INSERT INTO task (title, owner_aad_id, status, source, followups_sent, created_at, due_at)"
        " VALUES ('Old task', 'aad-1', 'OPEN', 'CHAT', 2, '2026-11-25 10:00:00', '2026-11-25 12:00:00')"
    )
    con.commit()
    con.close()

    init_db(f"sqlite:///{path}")
    [t] = repo.open_tasks_for("aad-1")
    assert t.title == "Old task" and t.followups_sent == 2 and t.thread_id is None
    repo.add_task(Task(title="New", owner_aad_id="aad-1", thread_id="100"))
    assert [x.thread_id for x in repo.open_tasks_for("aad-1")] == [None, "100"]

    from pa_agent.db.engine import add_missing_columns, _engine

    assert add_missing_columns(_engine) == []  # idempotent
