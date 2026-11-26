from microsoft_teams.api import MessageActivity

from pa_agent.bot.handlers import remember
from pa_agent.db import repo

CHANNEL_MESSAGE = {
    "type": "message",
    "id": "1700000000000",
    "channelId": "msteams",
    "serviceUrl": "https://smba.trafficmanager.net/in/",
    "text": "<at>PA Agent</at> help",
    "from": {"id": "29:user", "name": "Ravi Kumar", "aadObjectId": "aad-ravi"},
    "recipient": {"id": "28:bot", "name": "PA Agent"},
    "conversation": {"id": "19:general@thread.tacv2", "conversationType": "channel", "isGroup": True},
    "channelData": {"team": {"id": "19:team@thread.tacv2"}, "channel": {"id": "19:general@thread.tacv2", "name": "General"}},
    "entities": [{"type": "mention", "text": "<at>PA Agent</at>", "mentioned": {"id": "28:bot", "name": "PA Agent"}}],
}


def test_remember_channel_message(db):
    act = MessageActivity.model_validate(CHANNEL_MESSAGE)
    assert act.is_recipient_mentioned()
    remember(act)

    c = repo.upsert_conversation("19:general@thread.tacv2", "")
    assert c.type == "channel" and c.team_id == "19:team@thread.tacv2"
    assert c.service_url.startswith("https://smba")
    p = repo.get_person("aad-ravi")
    assert p.name == "Ravi Kumar" and p.personal_conversation_id is None


def test_strip_mention():
    act = MessageActivity.model_validate(CHANNEL_MESSAGE)
    act.strip_mentions_text()
    assert act.text.strip() == "help"
