from datetime import time

import pytest

from pa_agent.config import Settings


def test_defaults(monkeypatch):
    s = Settings(_env_file=None)
    assert s.timezone == "Asia/Kolkata"
    assert s.eod_time == time(18, 30)
    assert s.transport == "http"
    assert not s.claude_configured


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("EOD_TIME", "19:00")
    monkeypatch.setenv("PA_ADMIN_IDS", "a, b ,")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "tok")
    s = Settings(_env_file=None)
    assert s.eod_time == time(19, 0)
    assert s.admin_ids == ["a", "b"]
    assert s.claude_configured


def test_bad_timezone(monkeypatch):
    monkeypatch.setenv("TIMEZONE", "Mars/Olympus")
    with pytest.raises(Exception):
        Settings(_env_file=None)


def test_unauthenticated_dev_mode_needs_no_credentials():
    assert not Settings(_env_file=None).unauthenticated_dev_mode
    assert Settings(_env_file=None, DEV_ALLOW_UNAUTHENTICATED=True).unauthenticated_dev_mode
    with_creds = Settings(_env_file=None, DEV_ALLOW_UNAUTHENTICATED=True, CLIENT_ID="x", CLIENT_SECRET="y")
    assert not with_creds.unauthenticated_dev_mode
