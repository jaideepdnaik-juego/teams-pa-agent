from datetime import datetime, timedelta

import pytest
from microsoft_teams.api import MessageActivity

from pa_agent.bot.handlers import handle_mom
from pa_agent.config import Settings
from pa_agent.db import Meeting, TaskSource, repo
from pa_agent.mom.events import NOT_A_MEETING_CHAT, record_meeting_end, record_meeting_start, request_mom
from pa_agent.mom.graph import GraphError
from pa_agent.mom.pipeline import generate_mom, mom_sweep
from tests.fakes import FakeContext, FakeLLM

CHAT = "19:meeting_abc@thread.v2"
MID = "MCMxOTptZWV0aW5n"  # base64 Teams meeting id
START = datetime(2026, 12, 1, 10, 30)  # 16:00 IST
END = datetime(2026, 12, 1, 11, 15)  # 16:45 IST

VTT = """WEBVTT

00:00:01.000 --> 00:00:05.000
<v Ravi Kumar>I'll share the APK by Friday.</v>

00:00:06.000 --> 00:00:08.000
<v Priya Shah>Great, thanks.</v>
"""

MINUTES = {
    "summary": "Acme build review.",
    "decisions": ["Ship on Friday"],
    "action_items": [{"task": "Share the APK", "owner": "Ravi Kumar", "due_at_local_iso": "2026-12-04T18:30:00"}],
}


class FakeTeams:
    def __init__(self, members=("aad-ravi", "aad-priya", "aad-guest"), info=("MSo1graph", "aad-org", "Acme sync")):
        self.members, self.info = list(members), info
        self.sent: list[tuple[str, str]] = []

    async def meeting_info(self, teams_meeting_id):
        return self.info

    async def chat_member_ids(self, chat_id):
        return self.members

    async def send(self, conversation_id, activity, *, service_url=None):
        self.sent.append((conversation_id, activity))


class FakeGraph:
    def __init__(self, transcripts=None, vtt=VTT, error=None):
        self.transcripts = [{"id": "t1", "createdDateTime": "2026-12-01T10:31:00Z"}] if transcripts is None else transcripts
        self.vtt, self.error = vtt, error
        self.calls = []

    async def list_transcripts(self, organizer, meeting_id):
        self.calls.append(("list", organizer, meeting_id))
        if self.error:
            raise self.error
        return self.transcripts

    async def transcript_vtt(self, organizer, meeting_id, transcript_id):
        self.calls.append(("vtt", transcript_id))
        return self.vtt


@pytest.fixture
def settings():
    return Settings(_env_file=None, PA_ADMIN_IDS="aad-admin")


@pytest.fixture
def people(db):
    for aad, name, dm in [("aad-ravi", "Ravi Kumar", "a:dm-ravi"), ("aad-priya", "Priya Shah", "a:dm-priya"),
                          ("aad-admin", "Asha Admin", "a:dm-admin"), ("aad-guest", "Guest", None)]:
        repo.upsert_person(aad, name, personal_conversation_id=dm)


def ended_meeting(**kw):
    base = dict(teams_meeting_id=MID, chat_id=CHAT, subject="Acme sync", started_at=START, ended_at=END)
    base.update(kw)
    return repo.add_meeting(Meeting(**base))


async def _generate(meeting, teams=None, graph=None, llm=None, settings=None):
    return await generate_mom(
        meeting, teams=teams or FakeTeams(), graph=graph or FakeGraph(), llm=llm or FakeLLM(data=MINUTES),
        settings=settings or Settings(_env_file=None, PA_ADMIN_IDS="aad-admin"), now=END + timedelta(minutes=10),
    )


async def test_generate_mom_end_to_end(people, settings):
    m = ended_meeting()
    teams, graph, llm = FakeTeams(), FakeGraph(), FakeLLM(data=MINUTES)
    outcome = await _generate(m, teams, graph, llm, settings)

    assert outcome.status == "posted" and outcome.sent_to == 3  # Ravi, Priya, admin; the guest can't be DMed
    assert sorted(c for c, _ in teams.sent) == ["a:dm-admin", "a:dm-priya", "a:dm-ravi"]
    text = teams.sent[0][1]
    assert text.startswith("📝 **MOM: Acme sync** (Tue 1 Dec)") and "Ship on Friday" in text
    assert graph.calls == [("list", "aad-org", "MSo1graph"), ("vtt", "t1")]
    assert "Ravi Kumar: I'll share the APK by Friday." in llm.calls[0][1]

    saved = repo.latest_meeting(MID)
    assert (saved.online_meeting_id, saved.organizer_aad_id, saved.transcript_id) == ("MSo1graph", "aad-org", "t1")
    assert saved.mom_posted_at == END + timedelta(minutes=10) and saved.mom_text == text
    [task] = repo.open_tasks_for("aad-ravi")
    assert (task.title, task.source, task.conversation_id) == ("Share the APK", TaskSource.MOM, CHAT)
    assert f"**#{task.id}** Share the APK" in text


async def test_generate_mom_admins_only(people):
    teams = FakeTeams()
    s = Settings(_env_file=None, PA_ADMIN_IDS="aad-admin", MOM_RECIPIENTS="admins")
    outcome = await _generate(ended_meeting(), teams=teams, settings=s)
    assert outcome.sent_to == 1 and [c for c, _ in teams.sent] == ["a:dm-admin"]


async def test_generate_mom_not_ready_and_errors(people):
    assert (await _generate(ended_meeting(), graph=FakeGraph(transcripts=[]))).status == "not_ready"
    # a transcript from an earlier occurrence of a recurring meeting doesn't count
    old = [{"id": "t0", "createdDateTime": "2026-11-24T10:31:00Z"}]
    assert (await _generate(ended_meeting(), graph=FakeGraph(transcripts=old))).status == "not_ready"
    assert (await _generate(ended_meeting(), graph=FakeGraph(vtt="WEBVTT\n"))).status == "not_ready"

    out = await _generate(ended_meeting(), graph=FakeGraph(error=GraphError("nope", 403)))
    assert out.status == "error" and "refused access" in out.message
    out = await _generate(ended_meeting(), teams=FakeTeams(info=(None, None, None)))
    assert out.status == "error" and "which online meeting" in out.message

    from pa_agent.llm import LLMError

    class Boom(FakeLLM):
        async def extract(self, *a, **kw):
            raise LLMError("rate limited")

    out = await _generate(ended_meeting(), llm=Boom())
    assert out.status == "error" and "rate limited" in out.message
    assert repo.open_tasks_for("aad-ravi") == []


async def test_transcript_is_not_reused_across_occurrences(people):
    await _generate(ended_meeting())
    second = ended_meeting(started_at=START + timedelta(days=7), ended_at=END + timedelta(days=7))
    graph = FakeGraph()  # still only t1, which the first occurrence used
    assert (await _generate(second, graph=graph)).status == "not_ready"


def test_meeting_events_open_new_rows_for_recurring_meetings(db):
    m1 = record_meeting_start(MID, CHAT, "Acme sync", START)
    assert record_meeting_end(MID, CHAT, "Acme sync", END).id == m1.id
    repo.update_meeting(m1.id, mom_posted_at=END)

    m2 = record_meeting_start(MID, CHAT, "Acme sync", START + timedelta(days=7))
    assert m2.id != m1.id and m2.started_at == START + timedelta(days=7)
    assert record_meeting_end(MID, CHAT, "Acme sync", END + timedelta(days=7)).id == m2.id
    # an end without a start event still creates a row
    assert record_meeting_end("other", CHAT, "Ad hoc", END).teams_meeting_id == "other"


async def test_mom_sweep_waits_then_gives_up(people, settings):
    m = ended_meeting()
    teams = FakeTeams()
    graph = FakeGraph(transcripts=[])
    llm = FakeLLM(data=MINUTES)
    s = Settings(_env_file=None, PA_ADMIN_IDS="aad-admin", MOM_GIVE_UP_HOURS=1)

    assert await mom_sweep(teams=teams, graph=graph, llm=llm, settings=s, now=END + timedelta(minutes=1)) == 0
    assert graph.calls == []  # too soon after the end
    assert await mom_sweep(teams=teams, graph=graph, llm=llm, settings=s, now=END + timedelta(minutes=30)) == 0
    assert repo.latest_meeting(MID).gave_up_at is None and teams.sent == []

    await mom_sweep(teams=teams, graph=graph, llm=llm, settings=s, now=END + timedelta(hours=1, minutes=5))
    assert repo.latest_meeting(MID).gave_up_at is not None
    [(conv, text)] = teams.sent
    assert conv == "a:dm-admin" and "couldn't write the minutes for **Acme sync**" in text
    assert repo.meetings_awaiting_mom() == []
    assert m.id == repo.latest_meeting(MID).id


async def test_mom_sweep_posts_when_transcript_appears(people, settings):
    ended_meeting()
    teams = FakeTeams()
    n = await mom_sweep(teams=teams, graph=FakeGraph(), llm=FakeLLM(data=MINUTES), settings=settings,
                        now=END + timedelta(minutes=10))
    assert n == 1 and len(teams.sent) == 3
    assert repo.meetings_awaiting_mom() == []


def _mom_msg(meeting=True, conv=CHAT):
    data = {
        "type": "message", "id": "1", "text": "<at>PA Agent</at> mom",
        "from": {"id": "29:priya", "name": "Priya Shah", "aadObjectId": "aad-priya"},
        "recipient": {"id": "28:bot", "name": "PA Agent"},
        "conversation": {"id": conv, "conversationType": "groupChat"},
        "channelData": {"meeting": {"id": MID}} if meeting else {},
    }
    return MessageActivity.model_validate(data)


def test_request_mom(db):
    assert request_mom(_mom_msg(meeting=False), END) == NOT_A_MEETING_CHAT
    m = request_mom(_mom_msg(), END)
    assert (m.teams_meeting_id, m.chat_id, m.ended_at, m.requested_by_aad_id) == (MID, CHAT, END, "aad-priya")
    assert request_mom(_mom_msg(), END + timedelta(hours=1)).id == m.id  # same meeting, ended_at kept
    assert repo.latest_meeting(MID).ended_at == END


async def test_handle_mom_command(people, settings):
    ctx = FakeContext(_mom_msg())
    teams = FakeTeams()
    await handle_mom(ctx, teams, FakeGraph(), FakeLLM(data=MINUTES), settings)
    assert [t for _, t in ctx.sent] == ["📝 Working on the minutes. I'll DM them when they're ready.",
                                        "✅ Minutes sent by DM to 3 people."]  # requester Priya is a member: no dup
    # asking again resends a copy instead of re-running Claude
    ctx2, teams2, llm2 = FakeContext(_mom_msg()), FakeTeams(), FakeLLM(data=MINUTES)
    await handle_mom(ctx2, teams2, FakeGraph(), llm2, settings)
    assert "DMed you a copy" in ctx2.sent[0][1] and llm2.calls == []
    assert teams2.sent[0][0] == "a:dm-priya"


async def test_handle_mom_not_ready_and_misconfigured(people, settings):
    ctx = FakeContext(_mom_msg())
    await handle_mom(ctx, FakeTeams(), FakeGraph(transcripts=[]), FakeLLM(data=MINUTES), settings)
    assert "keep checking for the next 3 hours" in ctx.sent[-1][1]

    ctx = FakeContext(_mom_msg())
    await handle_mom(ctx, FakeTeams(), None, FakeLLM(), settings)
    assert "MOMs need Claude" in ctx.sent[0][1]

    ctx = FakeContext(_mom_msg(meeting=False))
    await handle_mom(ctx, FakeTeams(), FakeGraph(), FakeLLM(), settings)
    assert ctx.sent[0][1] == NOT_A_MEETING_CHAT
