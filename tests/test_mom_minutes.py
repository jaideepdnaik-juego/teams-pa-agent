from datetime import datetime, time
from zoneinfo import ZoneInfo

from pa_agent.db import TaskSource, repo
from pa_agent.mom.minutes import (
    SCHEMA,
    Minutes,
    interpret_minutes,
    render_mom,
    track_action_items,
    write_minutes,
)
from tests.fakes import FakeLLM

IST = ZoneInfo("Asia/Kolkata")
ENDED = datetime(2026, 12, 1, 11, 15)  # Tue 16:45 IST

DATA = {
    "summary": "The team reviewed the Acme build.",
    "decisions": ["Ship the APK to Acme on Friday", "  "],
    "action_items": [
        {"task": "Share the APK", "owner": "Ravi Kumar", "due_at_local_iso": "2026-12-04T18:30:00"},
        {"task": "Send new art assets", "owner": "Client team", "due_at_local_iso": None},
        {"task": "Book the review", "owner": None, "due_at_local_iso": "2026-11-01T10:00:00"},  # past -> no due
        {"task": "  ", "owner": "Ravi", "due_at_local_iso": None},
    ],
}


def test_interpret_minutes():
    m = interpret_minutes(DATA, ENDED, IST)
    assert m.summary == "The team reviewed the Acme build."
    assert m.decisions == ["Ship the APK to Acme on Friday"]
    assert [(a.task, a.owner, a.due_at) for a in m.action_items] == [
        ("Share the APK", "Ravi Kumar", datetime(2026, 12, 4, 13, 0)),
        ("Send new art assets", "Client team", None),
        ("Book the review", None, None),
    ]
    assert interpret_minutes({}, ENDED, IST) == Minutes(summary="")


async def test_write_minutes_uses_smart_tier_and_context():
    class Recorder(FakeLLM):
        async def extract(self, prompt, schema, *, system="", tier="fast"):
            self.tier, self.schema = tier, schema
            return await super().extract(prompt, schema, system=system, tier=tier)

    llm = Recorder(data=DATA)
    m = await write_minutes(llm, title="Acme sync", ended_utc=ENDED, participants=["Ravi Kumar", "Priya Shah"],
                            transcript="Ravi Kumar: hi", tz=IST, eod=time(18, 30))
    assert llm.tier == "smart" and llm.schema is SCHEMA
    prompt = llm.calls[0][1]
    assert "Meeting: Acme sync" in prompt and "Ended: Tuesday 2026-12-01 16:45" in prompt
    assert "Participants: Ravi Kumar, Priya Shah" in prompt and "Ravi Kumar: hi" in prompt
    assert len(m.action_items) == 3


def test_track_action_items_and_render(db):
    repo.upsert_person("aad-ravi", "Ravi Kumar")
    m = interpret_minutes(DATA, ENDED, IST)
    assert track_action_items(m, chat_id="19:meeting_x@thread.v2", meeting_ref="mtg-1", created_by="aad-org") == 1

    [t] = repo.open_tasks_for("aad-ravi")
    assert (t.title, t.source, t.conversation_id, t.created_by_aad_id) == (
        "Share the APK", TaskSource.MOM, "19:meeting_x@thread.v2", "aad-org")
    assert t.due_at == datetime(2026, 12, 4, 13, 0)

    text = render_mom("Acme sync", ENDED, m, IST)
    assert text.startswith("📝 **MOM: Acme sync** (Tue 1 Dec)")
    assert "**Summary**\n\nThe team reviewed the Acme build." in text
    assert "**Decisions**\n\n- Ship the APK to Acme on Friday" in text
    assert f"- **#{t.id}** Share the APK (Ravi Kumar): due Fri 4 Dec 6:30 PM" in text
    assert "- Send new art assets (Client team)" in text
    assert "- Book the review (no owner)" in text
    assert "EOD reminders" in text


def test_render_without_action_items():
    text = render_mom("", ENDED, Minutes(summary="Quick chat."), IST)
    assert text.startswith("📝 **MOM: Meeting**") and "None recorded." in text and "EOD reminders" not in text
