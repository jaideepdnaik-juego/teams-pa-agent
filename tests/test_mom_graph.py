import httpx2
import pytest

from pa_agent.config import Settings
from pa_agent.mom.graph import GraphClient, GraphError, msal_token_provider
from pa_agent.mom.vtt import parse_vtt, speakers, transcript_text

VTT = """WEBVTT

0a1b2c3d-1
00:00:03.640 --> 00:00:07.120
<v Ravi Kumar>Hi everyone, quick sync on the Acme build.</v>

0a1b2c3d-2
00:00:07.500 --> 00:00:09.000
<v Ravi Kumar>The APK is almost ready.</v>

NOTE this is a comment

00:00:10.000 --> 00:00:14.000
<v Priya Shah>Great. Can you share it by Friday?
I&#39;ll review it Monday.</v>

00:00:15.000 --> 00:00:16.000
<v Ravi Kumar>Sure.</v>

00:00:17.000 --> 00:00:18.000
no voice tag here
"""


def test_parse_vtt():
    turns = parse_vtt(VTT)
    assert turns == [
        ("Ravi Kumar", "Hi everyone, quick sync on the Acme build. The APK is almost ready."),
        ("Priya Shah", "Great. Can you share it by Friday? I'll review it Monday."),
        ("Ravi Kumar", "Sure."),
        ("Unknown", "no voice tag here"),
    ]
    assert speakers(turns) == ["Ravi Kumar", "Priya Shah"]
    assert transcript_text(turns).splitlines()[1] == "Priya Shah: Great. Can you share it by Friday? I'll review it Monday."


def test_parse_vtt_crlf_and_empty():
    assert parse_vtt("WEBVTT\r\n\r\n00:00:01.000 --> 00:00:02.000\r\n<v A>x</v>\r\n") == [("A", "x")]
    assert parse_vtt("WEBVTT\n") == []


def test_transcript_text_truncates_middle():
    turns = [("A", "x" * 50), ("B", "y" * 50), ("C", "z" * 50)]
    out = transcript_text(turns, max_chars=60)
    assert out.startswith("A: xxx") and out.endswith("zzz") and "omitted for length" in out


def _client(handler):
    async def token():
        return "tok"

    return GraphClient(token, httpx2.AsyncClient(transport=httpx2.MockTransport(handler)))


async def test_graph_list_and_fetch_transcript():
    seen = []

    def handler(request):
        seen.append(request)
        assert request.headers["Authorization"] == "Bearer tok"
        if request.url.path.endswith("/content"):
            return httpx2.Response(200, text=VTT)
        return httpx2.Response(200, json={"value": [{"id": "t1", "createdDateTime": "2026-12-01T11:00:00Z"}]})

    graph = _client(handler)
    assert await graph.list_transcripts("org-aad", "MSo1") == [{"id": "t1", "createdDateTime": "2026-12-01T11:00:00Z"}]
    assert (await graph.transcript_vtt("org-aad", "MSo1", "t1")).startswith("WEBVTT")
    assert seen[0].url.path == "/v1.0/users/org-aad/onlineMeetings/MSo1/transcripts"
    assert seen[1].url.params["$format"] == "text/vtt"


async def test_graph_errors_carry_status():
    graph = _client(lambda r: httpx2.Response(403, json={"error": {"message": "Insufficient privileges"}}))
    with pytest.raises(GraphError) as err:
        await graph.list_transcripts("org", "m")
    assert err.value.status == 403 and "Insufficient privileges" in str(err.value)


def test_msal_provider_needs_credentials():
    with pytest.raises(GraphError):
        msal_token_provider(Settings(_env_file=None))


async def test_msal_provider_is_lazy_and_wraps_errors(monkeypatch):
    import pa_agent.mom.graph as g

    created = []

    class BrokenMsal:
        def __init__(self, *a, **kw):
            created.append(kw["authority"])
            raise ValueError("Tenant 'z' not found")

    monkeypatch.setattr(g.msal, "ConfidentialClientApplication", BrokenMsal)
    token = msal_token_provider(Settings(_env_file=None, CLIENT_ID="a", CLIENT_SECRET="b", TENANT_ID="z"))
    assert created == []  # nothing happens at startup
    with pytest.raises(GraphError, match="Graph sign-in failed"):
        await token()
    assert created == ["https://login.microsoftonline.com/z"]
