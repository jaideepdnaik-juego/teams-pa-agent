"""Builds the Teams app and runs it with the configured transport."""

from __future__ import annotations

import asyncio
import logging

import uvicorn
from fastapi import FastAPI
from microsoft_teams.apps import App
from microsoft_teams.apps.http.fastapi_adapter import FastAPIAdapter

from . import __version__
from .bot.handlers import register_handlers
from .config import Settings
from .db import init_db
from .llm import LLM, ClaudeLLM
from .mom.graph import GraphClient, GraphError
from .scheduler import build_scheduler

log = logging.getLogger(__name__)


def _health_api() -> FastAPI:
    api = FastAPI(title="Teams PA Agent", version=__version__)

    @api.get("/health")
    async def health() -> dict:
        return {"status": "ok", "version": __version__}

    return api


def create_graph(settings: Settings) -> GraphClient | None:
    try:
        return GraphClient.from_settings(settings)
    except GraphError as e:
        log.warning("MOMs are disabled: %s", e)
        return None


def create_app(
    settings: Settings, llm: LLM | None = None, graph: GraphClient | None = None
) -> tuple[App, FastAPI]:
    """Create the Teams App plus the FastAPI app that serves /health (and /api/messages in http mode)."""
    api = _health_api()
    creds = dict(
        client_id=settings.client_id or None,
        client_secret=settings.client_secret or None,
        tenant_id=settings.tenant_id or None,
    )
    if settings.dev_allow_unauthenticated and not settings.unauthenticated_dev_mode:
        log.warning("DEV_ALLOW_UNAUTHENTICATED is ignored because bot credentials are configured.")
    if settings.transport == "socket":
        app = App(socket_mode=True, **creds)
    elif settings.unauthenticated_dev_mode:
        log.warning("DEV MODE: accepting unauthenticated requests. Use only with Agents Playground on localhost.")
        app = App(
            http_server_adapter=FastAPIAdapter(app=api), dangerously_allow_unauthenticated_requests=True, **creds
        )
    else:
        app = App(http_server_adapter=FastAPIAdapter(app=api), **creds)
    register_handlers(app, llm, settings, graph)
    return app, api


async def run(settings: Settings) -> None:
    if not settings.teams_configured:
        log.warning("CLIENT_ID / CLIENT_SECRET / TENANT_ID are not set: Teams will not be able to reach the bot.")
    if not settings.claude_configured:
        log.warning("No CLAUDE_CODE_OAUTH_TOKEN or ANTHROPIC_API_KEY: AI features are disabled.")

    init_db(settings.database_url)
    llm = ClaudeLLM(settings) if settings.claude_configured else None
    graph = create_graph(settings)
    app, api = create_app(settings, llm, graph)
    log.info("Starting Teams PA Agent v%s (transport=%s, port=%s)", __version__, settings.transport, settings.port)

    scheduler = build_scheduler(app, settings, llm, graph)
    scheduler.start()
    for job in scheduler.get_jobs():
        log.info("Scheduled %s: next run %s", job.name, job.next_run_time)

    if settings.transport == "socket":
        # Socket Mode has no inbound HTTP server, so serve /health separately.
        health = uvicorn.Server(uvicorn.Config(api, host="0.0.0.0", port=settings.port, log_level="warning"))
        await asyncio.gather(app.start(), health.serve())
    else:
        await app.start(settings.port)
