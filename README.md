# Teams PA Agent

An AI **project-analyst agent** for Microsoft Teams. It runs locally in Docker and acts as a bot in your Teams chats and channels.

## What it does (MVP)

| Feature | What happens |
|---|---|
| **ETA follow-ups** | Picks up commitments like "I'll share the build by 5pm" from chat, tracks them, and nudges owners at EOD if they're overdue |
| **Client-call reminders** | A DM before each recurring client call, with a short brief of open items |
| **MOMs** | After a Teams meeting, pulls the transcript and DMs Minutes of Meeting with decisions and action items |
| **Task assignment** | `@PA assign UI fixes to Ravi by Friday` creates the task and notifies Ravi |

## How it's built

```
Teams  ⇄  bot (Python, Microsoft Teams SDK)  ⇄  Claude (Agent SDK, your Claude subscription)
                    │
                    ├── scheduler (APScheduler): EOD sweep, reminders, transcript polling
                    └── SQLite: tasks, ETAs, meetings, MOMs
```

Everything runs in `docker compose` on your machine. No cloud hosting is needed.

## Repository layout

```
src/pa_agent/     application code
tests/            unit tests
docs/             setup guides
appPackage/       Teams app manifest and icons
```

## Status

🚧 Under active development.

- [x] Bot skeleton (help / whoami / ping / aicheck), Docker, tunnel, Teams manifest, Claude, database
- [x] ETA capture + EOD follow-ups (`done` / `mytasks` / admin `eod`)
- [x] Task assignment via chat (`assign` / `reschedule` / `cancel` / `tasks @someone`)
- [x] Weekly client-call reminders by DM (`addcall` / `calls` / `removecall`)
- [x] MOMs from meeting transcripts, by DM (automatic after meetings, or `mom`)

**Get started:** see [docs/SETUP.md](docs/SETUP.md).

## Development

Run the tests in the same Linux image the bot uses (works on Windows even where Application Control
blocks compiled wheels in a local venv):

```bash
docker compose run --rm test
```

Or locally:

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest
```
