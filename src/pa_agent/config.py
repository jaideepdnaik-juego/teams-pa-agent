"""Application settings, loaded from environment variables (and a local .env file)."""

from __future__ import annotations

from datetime import time
from functools import lru_cache
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- Teams bot registration (names match what the Teams SDK reads) ---
    client_id: str = Field(default="", alias="CLIENT_ID")
    client_secret: str = Field(default="", alias="CLIENT_SECRET")
    tenant_id: str = Field(default="", alias="TENANT_ID")

    # How Teams reaches the bot:
    #   socket: the bot dials out to Teams (no tunnel needed, preview feature)
    #   http:   Teams calls https://<public-url>/api/messages (needs the tunnel service)
    transport: Literal["socket", "http"] = Field(default="http", alias="TRANSPORT")
    port: int = Field(default=3978, alias="PORT")

    # --- Claude ---
    # Authentication comes from CLAUDE_CODE_OAUTH_TOKEN (subscription) or ANTHROPIC_API_KEY,
    # which the Claude CLI reads directly. We only check that one of them is present.
    claude_oauth_token: str = Field(default="", alias="CLAUDE_CODE_OAUTH_TOKEN")
    anthropic_api_key: str = Field(default="", alias="ANTHROPIC_API_KEY")
    claude_fast_model: str = Field(default="haiku", alias="CLAUDE_FAST_MODEL")
    claude_smart_model: str = Field(default="sonnet", alias="CLAUDE_SMART_MODEL")
    claude_timeout_seconds: int = Field(default=120, alias="CLAUDE_TIMEOUT_SECONDS")

    # --- Schedule ---
    timezone: str = Field(default="Asia/Kolkata", alias="TIMEZONE")
    eod_time: time = Field(default=time(18, 30), alias="EOD_TIME")
    workdays: str = Field(default="mon-fri", alias="WORKDAYS")

    # --- ETA capture ---
    # Pick up commitments like "I'll share the build by 5pm" from chat/channel messages.
    eta_capture: bool = Field(default=True, alias="ETA_CAPTURE")
    # How to acknowledge a captured ETA: "reply" (short threaded reply) or "off" (silent).
    eta_ack: Literal["reply", "off"] = Field(default="reply", alias="ETA_ACK")
    # Extractions below this confidence (0-1) are ignored.
    eta_min_confidence: float = Field(default=0.7, alias="ETA_MIN_CONFIDENCE")

    # --- Client calls ---
    # How long before a weekly client call the attendees get their reminder DM.
    call_remind_minutes: int = Field(default=30, alias="CALL_REMIND_MINUTES")

    # --- MOMs ---
    # Who gets the minutes by DM: "attendees" (meeting chat members the bot can DM, plus admins) or "admins".
    mom_recipients: Literal["attendees", "admins"] = Field(default="attendees", alias="MOM_RECIPIENTS")
    # Stop waiting for a meeting's transcript this many hours after it ends.
    mom_give_up_hours: float = Field(default=3, alias="MOM_GIVE_UP_HOURS")

    # --- Storage ---
    database_url: str = Field(default="sqlite:///./data/pa_agent.db", alias="DATABASE_URL")

    # --- People ---
    # Comma-separated Entra (AAD) object IDs of people who get PA summaries (e.g. you).
    pa_admin_ids: str = Field(default="", alias="PA_ADMIN_IDS")

    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    # Local testing with Microsoft 365 Agents Playground only: accept unsigned requests.
    # Ignored (with a warning) whenever real bot credentials are configured.
    dev_allow_unauthenticated: bool = Field(default=False, alias="DEV_ALLOW_UNAUTHENTICATED")

    @property
    def unauthenticated_dev_mode(self) -> bool:
        return self.dev_allow_unauthenticated and not (self.client_id or self.client_secret)

    @field_validator("timezone")
    @classmethod
    def _valid_tz(cls, v: str) -> str:
        ZoneInfo(v)  # raises if unknown
        return v

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def admin_ids(self) -> list[str]:
        return [x.strip() for x in self.pa_admin_ids.split(",") if x.strip()]

    @property
    def claude_configured(self) -> bool:
        return bool(self.claude_oauth_token or self.anthropic_api_key)

    @property
    def teams_configured(self) -> bool:
        return bool(self.client_id and self.client_secret and self.tenant_id)


@lru_cache
def get_settings() -> Settings:
    return Settings()
