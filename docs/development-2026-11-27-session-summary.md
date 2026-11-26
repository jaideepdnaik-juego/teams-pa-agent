# Development session summary: 26–27 Nov 2026

**Scope:** take teams-pa-agent from foundations (8 commits) to all four MVP features, built and unit-tested.
**Result:** 18 commits (`78dc3c8` … `713ae0a`). Tests went from 13 to 153, all passing in Docker, and the bot image builds and boots.
**Status:** nothing has been verified against real Teams or real Claude yet. That is the next step (see [Next steps](#next-steps)).

## 1. Build and tooling

- **`docker compose build`** worked on the first run, and the container served `/health` with the Claude CLI bundled.
- **Rebuild time:** dependencies now sit in a cached layer, so code-only rebuilds dropped from about 7 min to about 10 s.
- **Fixed a broken image:** a stale `build/` directory from the dependency layer shadowed the real source, so the bot crashed at import. The runtime stage now import-checks `pa_agent` so this fails the build.
- **Tests run in Docker:** `docker compose run --rm test`. Windows Application Control on the dev machine blocks SQLAlchemy's compiled extension in a local venv.
- **Database:** `init_db()` adds missing columns to existing tables at startup, so schema additions keep existing data.

## 2. Features

### Feature 1: ETA capture + EOD follow-ups
- **Capture:** a regex pre-filter (commitment cue + time cue, no questions) keeps ordinary chat away from the model. Candidates go to one **Haiku** extraction. The answer is validated (confidence ≥ `ETA_MIN_CONFIDENCE`, no past or absurd deadlines) and stored as a `Task`.
- **Background processing:** capture runs as a background task so Teams gets its HTTP 200 quickly. The SDK holds the response until the handler returns.
- **Owner:** the speaker, an @mentioned person, or a uniquely known name.
- **Ack:** `ETA_ACK=reply` posts a short "📌 Noted" in the thread (or quotes the message in group chats). `off` captures silently.
- **Closing tasks:** `done <id>`, or a bare `done` in the same thread or chat. Unaddressed messages count only if the whole message is a done-marker.
- **Commands:** `mytasks` lists your open tasks. Admins can run the EOD sweep on demand with `eod`.
- **EOD sweep** at `EOD_TIME` on `WORKDAYS`:
  - DMs owners who have a 1:1 chat with the bot, otherwise @mentions them in the original thread or chat,
  - nudges each task at most once a day,
  - sends an admin summary to `PA_ADMIN_IDS`.

### Feature 2: Task assignment
- **Assigning:** `assign <what> to <who> [by <when>]`. Anyone can assign, and the assignee is only notified (no accept step, no Done button).
- **Who:** an @mention is preferred. When Teams omits the Entra ID from the mention, the bot looks it up through the conversation members API. A uniquely known name or `me` also works.
- **Deadline phrases** go through one Haiku call, `resolve_when`.
- **Notification:** in a channel or group chat, the confirmation @mentions the assignee. From a 1:1 chat, the assignee gets a DM, or the assigner is told they can't be reached.
- **Other commands:**
  - `reschedule <id> <when>` changes a deadline, so a changed ETA doesn't create a duplicate task.
  - `cancel <id>` drops a task.
  - `tasks @someone` lists someone else's open tasks.
- **Bug fixed:** the SDK's `strip_mentions_text()` removed every mention, so `assign X to @Ravi` would have lost Ravi. `plain_text()` now removes only the bot's own mention.

### Feature 3: Weekly client-call reminders (by DM)
- **Commands:** `addcall <name> every <day> <time> with @people`, `calls`, `removecall <id>`.
- **Reminder:** a per-minute job DMs the creator and attendees `CALL_REMIND_MINUTES` (default 30) before the call, once per occurrence. It catches up if the bot restarts inside the reminder window.
- **Brief:**
  - open tasks from the chat where the call was added (the attendees' tasks if it was added from a 1:1), with overdue items flagged,
  - tasks closed since the last call.

  The brief makes no LLM call.

### Feature 4: MOMs (by DM)
- **Trigger:** Teams' `meetingEnd` event creates a `Meeting` row. A 5-minute job fetches the transcript from Graph once Teams publishes it.
- **Graph access:** a minimal Graph client with an app-only token via MSAL, using the existing RSC permission `OnlineMeetingTranscript.Read.Chat`. No tenant-admin consent and no Graph SDK dependency.
- **Writing:** the WebVTT transcript becomes "Speaker: text" turns. One **Sonnet** call produces the summary, decisions and action items.
- **Action items** with a known owner become `MOM` tasks with EOD follow-ups. Others, such as client-side owners, are listed but not tracked.
- **Delivery:** a DM to meeting-chat members the bot can reach plus admins (`MOM_RECIPIENTS=admins` for admins only).
- **Manual:** `@PA Agent mom` in a meeting chat. If the minutes already exist, it resends a copy.
- **Recurring meetings:** one row per occurrence, and a transcript is never reused.
- **Give-up:** after `MOM_GIVE_UP_HOURS` (default 3) without a transcript, the bot gives up and DMs the reason.
- **Bug fixed:** MSAL performs network discovery in its constructor, so a bad tenant crashed startup. It is now created lazily.

## 3. Decisions made with the user

| Topic | Decision |
|---|---|
| Who can assign tasks | Anyone |
| Assignee acceptance | Notify only, no accept step |
| Done button / Adaptive Card | Not wanted |
| Client-call reminders | DM (creator + attendees), not a channel post |
| MOMs | DM, not posted in the meeting chat |
| Improving delivery (channel posts etc.) | Later |

## 4. New settings (`.env.example`)

`ETA_CAPTURE`, `ETA_ACK`, `ETA_MIN_CONFIDENCE`, `CALL_REMIND_MINUTES`, `MOM_RECIPIENTS`, `MOM_GIVE_UP_HOURS`. The Teams app manifest is now **0.2.0**, and its command menu lists the new commands.

## 5. Other session notes

- **Pushing to GitHub:** VS Code offered to fork because Git was signed in as the personal account `jaideepdnaik`, while the repo belongs to `jaideepdnaik-juego`. Fixed per-repo with `git config credential.https://github.com.username jaideepdnaik-juego`. The commits had not been pushed yet when this was written.
- **Feature 1 reminders**, as explained to the user: Teams messages only, once a day at EOD for tasks already overdue. They come as a DM, or as an @mention in the original chat if the owner has never DMed the bot. There is no pre-deadline reminder and no escalation yet.

## Next steps

### 1. Push, then test in real Teams in this order
Each step depends on the previous one.
1. **Setup and smoke test:** `hi`, `ping`, `whoami`, then `aicheck`, the first real Claude call. Put your ID in `PA_ADMIN_IDS`.
2. **ETA capture:** an ETA in a test channel, then the 📌 reply, `mytasks`, `done` in the thread, and `eod` for the follow-up and admin summary.
3. **Assignment:** `assign … to @colleague by tomorrow`, then `reschedule` and `cancel`.
4. **Client call:** `addcall` for today, about 32 minutes ahead. The DM should arrive about 2 minutes later.
5. **MOM:** a short test meeting with the bot added, permissions approved and transcription on. Wait for the minutes, or use `mom`.

### 2. Least certain in real Teams
- Channel messages without an @mention reaching the bot (needs the RSC permission approved).
- Thread placement of replies and @mentions; the thread detection uses a preview SDK field.
- Mentions without Entra IDs, and the member-lookup fallback.
- The meeting-end event being delivered, the meeting info lookup, and Graph accepting the RSC transcript permission.
- Haiku extraction quality and latency on real messages (use `LOG_LEVEL=DEBUG`).
- Socket Mode (untested; use HTTP + ngrok).

### 3. Known limitations / later improvements
- English-only ETA detection; Hinglish such as "kal tak bhej dunga" is missed.
- No reminder before a deadline, and no escalation after repeated misses.
- No command to turn off ETA capture in a chat. `Conversation.track_etas` exists but nothing sets it.
- Tasks whose owner couldn't be identified don't show in anyone's `mytasks`.
- Client-call briefs are a plain list; a Sonnet summary could be added.
- Delivery channels: MOMs and reminders posted in chats or channels, on top of DMs.
- One pre-existing lint warning: `tests/test_config.py` asserts a blind `Exception` (ruff B017).

## Commits (oldest first)

| Commit | Message |
|---|---|
| `78dc3c8` | build(docker): cache dependency layer and add a test stage |
| `bad3a40` | feat(eta): commitment pre-filter and Haiku extraction |
| `6163c45` | feat(eta): store captured ETAs as tasks and acknowledge them |
| `f0423d5` | feat(bot): done and mytasks commands |
| `683e0ba` | fix(build): stale stub package shadowed the real source in the image |
| `3ea8e40` | feat(eta): EOD sweep with follow-ups and admin summary |
| `370570d` | docs: ETA capture and EOD follow-up setup, settings and troubleshooting |
| `b8cfe18` | feat(eta): deadline-phrase resolver; keep people's @mentions in command text |
| `36f6a6e` | feat(bot): assign tasks from chat |
| `323de2f` | feat(bot): reschedule, cancel and tasks @someone |
| `e267319` | docs: task assignment, reschedule and cancel |
| `4a6dcb6` | feat(db): add missing columns at startup; call and meeting fields |
| `8642225` | feat(calls): weekly client-call reminders by DM |
| `963c10b` | feat(mom): Graph transcript client and WebVTT parser |
| `6092e37` | feat(mom): write minutes with Sonnet and track action items |
| `e02e47f` | fix(mom): create the MSAL client lazily so a bad tenant can't crash startup |
| `707ad9c` | feat(mom): MOMs from meeting transcripts, delivered by DM |
| `713ae0a` | docs: client-call reminders and MOMs; app manifest 0.2.0 |
