"""Small, focused data-access helpers used by the bot and the scheduler."""

from __future__ import annotations

from datetime import datetime

from sqlmodel import select

from .engine import get_session
from .models import ClientCall, Conversation, Meeting, Person, Task, TaskStatus, utcnow


def upsert_person(
    aad_id: str, name: str = "", teams_id: str | None = None, personal_conversation_id: str | None = None
) -> Person:
    with get_session() as s:
        p = s.get(Person, aad_id) or Person(aad_id=aad_id)
        if name:
            p.name = name
        if teams_id:
            p.teams_id = teams_id
        if personal_conversation_id:
            p.personal_conversation_id = personal_conversation_id
        p.updated_at = utcnow()
        s.add(p)
        s.commit()
        return p


def upsert_conversation(
    conv_id: str,
    type_: str,
    name: str | None = None,
    team_id: str | None = None,
    channel_id: str | None = None,
    service_url: str | None = None,
) -> Conversation:
    with get_session() as s:
        c = s.get(Conversation, conv_id) or Conversation(id=conv_id, type=type_)
        c.type = type_ or c.type
        c.name = name or c.name
        c.team_id = team_id or c.team_id
        c.channel_id = channel_id or c.channel_id
        c.service_url = service_url or c.service_url
        c.updated_at = utcnow()
        s.add(c)
        s.commit()
        return c


def get_person(aad_id: str) -> Person | None:
    with get_session() as s:
        return s.get(Person, aad_id)


def find_people_by_name(fragment: str) -> list[Person]:
    frag = fragment.strip().lower()
    with get_session() as s:
        return [p for p in s.exec(select(Person)).all() if frag and frag in p.name.lower()]


def add_task(task: Task) -> Task:
    with get_session() as s:
        s.add(task)
        s.commit()
        s.refresh(task)
        return task


def open_tasks_due_before(cutoff_utc: datetime) -> list[Task]:
    with get_session() as s:
        q = (
            select(Task)
            .where(Task.status == TaskStatus.OPEN, Task.due_at.is_not(None), Task.due_at <= cutoff_utc)
            .order_by(Task.due_at)
        )
        return list(s.exec(q).all())


def open_tasks_for(owner_aad_id: str) -> list[Task]:
    with get_session() as s:
        q = select(Task).where(Task.status == TaskStatus.OPEN, Task.owner_aad_id == owner_aad_id)
        return list(s.exec(q.order_by(Task.due_at.is_(None), Task.due_at, Task.id)).all())


def get_task(task_id: int) -> Task | None:
    with get_session() as s:
        return s.get(Task, task_id)


def set_task_status(task_id: int, status: TaskStatus, at: datetime | None = None) -> Task | None:
    with get_session() as s:
        t = s.get(Task, task_id)
        if not t:
            return None
        t.status = status
        t.completed_at = (at or utcnow()) if status != TaskStatus.OPEN else None
        s.add(t)
        s.commit()
        return t


def update_task_due(task_id: int, due_at: datetime | None) -> Task | None:
    with get_session() as s:
        t = s.get(Task, task_id)
        if not t:
            return None
        t.due_at = due_at
        s.add(t)
        s.commit()
        return t


def record_followup(task_id: int, at: datetime | None = None) -> None:
    with get_session() as s:
        t = s.get(Task, task_id)
        if t:
            t.followups_sent += 1
            t.last_followup_at = at or utcnow()
            s.add(t)
            s.commit()


def get_conversation(conv_id: str) -> Conversation | None:
    with get_session() as s:
        return s.get(Conversation, conv_id)


def get_person_by_teams_id(teams_id: str) -> Person | None:
    with get_session() as s:
        return s.exec(select(Person).where(Person.teams_id == teams_id)).first()


def find_task_by_source(conversation_id: str, message_id: str) -> Task | None:
    with get_session() as s:
        q = select(Task).where(Task.conversation_id == conversation_id, Task.source_message_id == message_id)
        return s.exec(q).first()


def tasks_completed_since(since_utc: datetime) -> list[Task]:
    with get_session() as s:
        q = select(Task).where(Task.status == TaskStatus.DONE, Task.completed_at >= since_utc)
        return list(s.exec(q).all())


def count_open_due_after(cutoff_utc: datetime) -> int:
    with get_session() as s:
        q = select(Task).where(Task.status == TaskStatus.OPEN, Task.due_at > cutoff_utc)
        return len(s.exec(q).all())


def add_call(call: ClientCall) -> ClientCall:
    with get_session() as s:
        s.add(call)
        s.commit()
        s.refresh(call)
        return call


def get_call(call_id: int) -> ClientCall | None:
    with get_session() as s:
        return s.get(ClientCall, call_id)


def active_calls() -> list[ClientCall]:
    with get_session() as s:
        q = select(ClientCall).where(ClientCall.active == True).order_by(ClientCall.weekday, ClientCall.start_time)  # noqa: E712
        return list(s.exec(q).all())


def deactivate_call(call_id: int) -> None:
    with get_session() as s:
        c = s.get(ClientCall, call_id)
        if c:
            c.active = False
            s.add(c)
            s.commit()


def mark_call_reminded(call_id: int, at: datetime) -> None:
    with get_session() as s:
        c = s.get(ClientCall, call_id)
        if c:
            c.last_reminded_at = at
            s.add(c)
            s.commit()


def open_tasks_in_conversation(conversation_id: str) -> list[Task]:
    with get_session() as s:
        q = select(Task).where(Task.status == TaskStatus.OPEN, Task.conversation_id == conversation_id)
        return list(s.exec(q.order_by(Task.due_at.is_(None), Task.due_at, Task.id)).all())


def open_tasks_for_owners(owner_aad_ids: list[str]) -> list[Task]:
    with get_session() as s:
        q = select(Task).where(Task.status == TaskStatus.OPEN, Task.owner_aad_id.in_(owner_aad_ids))
        return list(s.exec(q.order_by(Task.due_at.is_(None), Task.due_at, Task.id)).all())


def latest_meeting(teams_meeting_id: str) -> Meeting | None:
    with get_session() as s:
        q = select(Meeting).where(Meeting.teams_meeting_id == teams_meeting_id).order_by(Meeting.id.desc())
        return s.exec(q).first()


def add_meeting(meeting: Meeting) -> Meeting:
    with get_session() as s:
        s.add(meeting)
        s.commit()
        s.refresh(meeting)
        return meeting


def update_meeting(meeting_id: int, **fields) -> Meeting:
    with get_session() as s:
        m = s.get(Meeting, meeting_id)
        for k, v in fields.items():
            setattr(m, k, v)
        s.add(m)
        s.commit()
        s.refresh(m)
        return m


def meetings_awaiting_mom() -> list[Meeting]:
    with get_session() as s:
        q = select(Meeting).where(
            Meeting.ended_at.is_not(None), Meeting.mom_posted_at.is_(None), Meeting.gave_up_at.is_(None)
        )
        return list(s.exec(q.order_by(Meeting.ended_at)).all())


def transcript_used(transcript_id: str, except_meeting_id: int | None = None) -> bool:
    with get_session() as s:
        q = select(Meeting).where(Meeting.transcript_id == transcript_id, Meeting.id != except_meeting_id)
        return s.exec(q).first() is not None
