"""Minimal Microsoft Graph client for meeting transcripts (app-only token via the bot's own credentials).

Access comes from the RSC permission OnlineMeetingTranscript.Read.Chat, which the meeting chat's owner
grants when adding the bot to the meeting. No tenant-wide Graph permission is needed.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import httpx2
import msal

from ..config import Settings

GRAPH = "https://graph.microsoft.com/v1.0"
SCOPE = ["https://graph.microsoft.com/.default"]

TokenProvider = Callable[[], Awaitable[str]]


class GraphError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def msal_token_provider(settings: Settings) -> TokenProvider:
    if not (settings.client_id and settings.client_secret and settings.tenant_id):
        raise GraphError("CLIENT_ID, CLIENT_SECRET and TENANT_ID are all needed for Microsoft Graph")
    app: msal.ConfidentialClientApplication | None = None

    def acquire() -> dict:
        nonlocal app
        if app is None:
            # Created lazily: the constructor contacts login.microsoftonline.com and raises on a bad tenant,
            # which must not crash the bot at startup.
            app = msal.ConfidentialClientApplication(
                settings.client_id,
                authority=f"https://login.microsoftonline.com/{settings.tenant_id}",
                client_credential=settings.client_secret,
            )
        # MSAL caches the token and only goes to the network when it's about to expire.
        return app.acquire_token_for_client(scopes=SCOPE)

    async def token() -> str:
        try:
            result = await asyncio.to_thread(acquire)
        except Exception as e:
            raise GraphError(f"Graph sign-in failed (check TENANT_ID / CLIENT_ID / CLIENT_SECRET): {e}") from e
        if "access_token" not in result:
            raise GraphError(f"Graph token request failed: {result.get('error_description') or result}")
        return result["access_token"]

    return token


class GraphClient:
    def __init__(self, token: TokenProvider, http: httpx2.AsyncClient | None = None):
        self._token = token
        self._http = http or httpx2.AsyncClient(timeout=60)

    @classmethod
    def from_settings(cls, settings: Settings) -> GraphClient:
        return cls(msal_token_provider(settings))

    async def _get(self, path: str, params: dict[str, str] | None = None) -> httpx2.Response:
        headers = {"Authorization": f"Bearer {await self._token()}"}
        resp = await self._http.get(f"{GRAPH}{path}", params=params, headers=headers)
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("error", {}).get("message", "")
            except ValueError:
                detail = resp.text[:200]
            raise GraphError(f"Graph {resp.status_code} for {path}: {detail}", resp.status_code)
        return resp

    async def list_transcripts(self, organizer_aad_id: str, online_meeting_id: str) -> list[dict[str, Any]]:
        resp = await self._get(f"/users/{organizer_aad_id}/onlineMeetings/{online_meeting_id}/transcripts")
        return list(resp.json().get("value", []))

    async def transcript_vtt(self, organizer_aad_id: str, online_meeting_id: str, transcript_id: str) -> str:
        resp = await self._get(
            f"/users/{organizer_aad_id}/onlineMeetings/{online_meeting_id}/transcripts/{transcript_id}/content",
            params={"$format": "text/vtt"},
        )
        return resp.text
