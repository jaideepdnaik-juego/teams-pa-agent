"""Database tables. All datetimes are stored as naive UTC."""

from __future__ import annotations

from datetime import UTC, datetime, time

from pydantic import NaiveDatetime
from enum import StrEnum

from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class TaskStatus(StrEnum):
    OPEN = "open"
    DONE = "done"
    CANCELLED = "cancelled"


class TaskSource(StrEnum):
    CHAT = "chat"  # ETA picked up from a chat message
    ASSIGNED = "assigned"  # "@PA assign ..." command
    MOM = "mom"  # action item from meeting minutes


class Person(SQLModel, table=True):
    """A Teams user the bot has seen."""

    aad_id: str = Field(primary_key=True)  # Entra object ID
    name: str = ""
    teams_id: str | None = None  # Bot Framework user ID (29:...)
    personal_conversation_id: str | None = None  # 1:1 chat with the bot, for DMs
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class Conversation(SQLModel, table=True):
    """A chat or channel the bot is in."""

    id: str = Field(primary_key=True)  # Teams conversation ID
    type: str = "personal"  # personal | groupChat | channel
    name: str | None = None
    team_id: str | None = None
    channel_id: str | None = None
    service_url: str | None = None
    track_etas: bool = True  # whether to pick up ETAs from messages here
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    updated_at: NaiveDatetime = Field(default_factory=utcnow)


class Task(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    title: str
    owner_aad_id: str | None = Field(default=None, index=True)
    owner_name: str = ""
    created_by_aad_id: str | None = None
    conversation_id: str | None = Field(default=None, index=True)  # base id, without ';messageid='
    thread_id: str | None = None  # channel reply-chain root message id, for replying in the thread
    source_message_id: str | None = None
    source: TaskSource = TaskSource.CHAT
    due_at: NaiveDatetime | None = Field(default=None, index=True)  # UTC
    status: TaskStatus = Field(default=TaskStatus.OPEN, index=True)
    followups_sent: int = 0
    last_followup_at: NaiveDatetime | None = None
    created_at: NaiveDatetime = Field(default_factory=utcnow)
    completed_at: NaiveDatetime | None = None


class ClientCall(SQLModel, table=True):
    """A recurring client call to remind the team about."""

    id: int | None = Field(default=None, primary_key=True)
    name: str
    # Chat/channel the call was set up in; its open tasks go into the brief ("" = none, use attendees' tasks).
    conversation_id: str = ""
    weekday: int  # 0 = Monday ... 6 = Sunday
    start_time: time  # local time (settings.timezone)
    remind_minutes_before: int = 30
    created_by_aad_id: str | None = None
    attendee_aad_ids: str = ""  # comma-separated Entra ids who get the reminder DM (plus the creator)
    last_reminded_at: NaiveDatetime | None = None
    active: bool = True
    created_at: NaiveDatetime = Field(default_factory=utcnow)

    @property
    def recipients(self) -> list[str]:
        ids = [self.created_by_aad_id or ""] + self.attendee_aad_ids.split(",")
        return list(dict.fromkeys(i.strip() for i in ids if i.strip()))


class Meeting(SQLModel, table=True):
    """A Teams meeting whose transcript we turn into a MOM."""

    id: int | None = Field(default=None, primary_key=True)
    teams_meeting_id: str | None = Field(default=None, index=True)  # base64 id from Teams events/channel data
    online_meeting_id: str | None = Field(default=None, index=True)  # Graph onlineMeeting id
    organizer_aad_id: str | None = None
    chat_id: str | None = Field(default=None, index=True)  # meeting chat conversation ID
    subject: str = ""
    started_at: NaiveDatetime | None = None
    ended_at: NaiveDatetime | None = None
    requested_by_aad_id: str | None = None  # someone asked for the MOM with the "mom" command
    transcript_id: str | None = None
    mom_text: str | None = None
    mom_posted_at: NaiveDatetime | None = None
    gave_up_at: NaiveDatetime | None = None  # no transcript appeared in time
    created_at: NaiveDatetime = Field(default_factory=utcnow)
