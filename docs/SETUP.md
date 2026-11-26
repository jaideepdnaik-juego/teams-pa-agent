# Setup guide

This gets the bot running on your machine and talking to you in Teams. Allow about 30–45 minutes the first time.

## 0. Prerequisites

- **Docker Desktop** installed and running.
- **Python 3** on the host (only used to build the Teams app zip).
- **Claude Pro (or Max) subscription.**
- **IT approval** for uploading custom apps in Teams (ask IT to allow "Upload custom apps" for you, or for a test team). Also ask them to confirm **meeting transcription** is enabled, which the MOM feature needs.

## 1. Get your Claude token

1. Install Claude Code on any machine where you can open a browser. See https://code.claude.com for the installer.
2. Run `claude setup-token`, log in with your Claude account, and copy the long-lived token (`sk-ant-oat01-...`).
3. In claude.ai → Settings → Usage, **claim the monthly Agent SDK credit**. Bot usage is billed against it.
4. In claude.ai → Settings → Privacy, turn **off "Help improve Claude"**, because team and client chat content passes through your account.

## 2. Get a public URL (ngrok, free)

1. Sign up at https://dashboard.ngrok.com.
2. Copy your **authtoken** (Getting Started → Your Authtoken).
3. Claim your free **static domain** (Domains), e.g. `something-something.ngrok-free.app`.

> Alternative: set `TRANSPORT=socket` to try Teams' preview "Socket Mode", where the bot dials out and no tunnel is needed. It's experimental and only works for newly registered bots, so use HTTP + ngrok if anything misbehaves.

## 3. Register the bot

You need three values: **Client ID** (= Bot ID), **Client secret** and **Tenant ID**.

**Tenant ID:** open `https://login.microsoftonline.com/juegostudioz.com/v2.0/.well-known/openid-configuration` in a browser. The GUID inside the `issuer` URL is your tenant ID.

**Option A: Teams Developer Portal (no Azure subscription)**
1. Go to https://dev.teams.microsoft.com → **Tools → Bot management → + New bot**. Name it `PA Agent`.
2. **Configure → Endpoint address:** `https://<your-ngrok-domain>/api/messages`.
3. **Client secrets → Add a client secret** and copy it. That's `CLIENT_SECRET`.
4. The bot's ID shown in the list is `CLIENT_ID`.

**Option B: Azure Bot resource (free F0 tier)**, if Option A isn't available to you
1. Azure portal → Create **Azure Bot** → Pricing tier **F0 (free)** → Type of App: **Single Tenant** → create a new Microsoft App ID.
2. **Configuration:** messaging endpoint `https://<your-ngrok-domain>/api/messages`. Copy the **Microsoft App ID** (`CLIENT_ID`) and **App Tenant ID** (`TENANT_ID`).
3. Open the app registration (Manage Password) → **New client secret** → copy the value (`CLIENT_SECRET`).
4. **Channels → Microsoft Teams → Apply.**

## 4. Configure and start

```bash
cp .env.example .env        # then fill in CLIENT_ID, CLIENT_SECRET, TENANT_ID,
                            # CLAUDE_CODE_OAUTH_TOKEN, NGROK_AUTHTOKEN, NGROK_DOMAIN
docker compose --profile tunnel up -d --build
docker compose logs -f bot
```

Check it's up: http://localhost:3978/health should return `{"status":"ok"}`. Requests from Teams show up in the ngrok inspector at http://localhost:4040.

(With `TRANSPORT=socket` you can skip the tunnel: `docker compose up -d --build`.)

## 5. Install the app in Teams

```bash
python scripts/build_app_package.py      # writes appPackage/build/pa-agent.zip
```

In Teams: **Apps → Manage your apps → Upload an app → Upload a custom app** → pick `pa-agent.zip` → **Add**. Then add it to a team or group chat too. The team/chat owner is asked to approve the read permissions there.

## 6. Smoke test

Send the bot a direct message:

| Message | Expected |
|---|---|
| `help` | The command list |
| `ping` | `pong 🏓` |
| `whoami` | Your Entra object ID. Put it in `PA_ADMIN_IDS` in `.env`, then `docker compose up -d` |
| `aicheck` | A one-line reply from Claude |

In a channel, @mention it: `@PA Agent help`.

## 7. ETA capture and EOD follow-ups

Once the bot is in a channel or group chat (and the read permission was approved), it reads messages there and picks up commitments such as *"I'll share the build by 5pm"*, *"will push the fix tomorrow noon"* or *"@Ravi will send the APK by EOD"*.

- Only messages with both a commitment word ("I'll", "will", "by", "ETA"...) and a time word ("5pm", "EOD", "tomorrow", "Friday"...) are sent to Claude (Haiku). Everything else costs nothing.
- Relative times resolve in `TIMEZONE`. "EOD" and a bare day ("by Friday") mean `EOD_TIME` on that day.
- A captured ETA gets a one-line **📌 Noted** reply (in the channel thread, or quoting the chat message). Set `ETA_ACK=off` to capture silently.
- To close a task, reply **done** in the same thread/chat, or send **done 12** to the bot. **mytasks** lists your open tasks.
- At `EOD_TIME` on `WORKDAYS`, owners of overdue tasks are reminded, at most once a day:
  - by **DM** if they have ever messaged the bot 1:1 (ask everyone to say `hi` to the bot once),
  - otherwise by an **@mention in the original thread/chat**.
- Everyone in `PA_ADMIN_IDS` gets an **EOD summary** by DM. Admins must have messaged the bot 1:1 at least once.

Settings (in `.env`, then `docker compose up -d`):

| Variable | Default | Meaning |
|---|---|---|
| `ETA_CAPTURE` | `true` | Turn ETA pickup on/off |
| `ETA_ACK` | `reply` | `reply` = short "Noted" reply, `off` = silent |
| `ETA_MIN_CONFIDENCE` | `0.7` | Ignore extractions Claude is less sure about |
| `EOD_TIME` / `WORKDAYS` | `18:30` / `mon-fri` | When the follow-up runs (e.g. `mon-sat`) |

To change a deadline: **reschedule 12 Monday noon**. To drop a task: **cancel 12**. The owner, the person who created the task, and admins can do both.

**Try it:** in a test channel write `I'll share the build by <a time 2 minutes from now>`. You should get a 📌 reply. Then DM the bot `mytasks`, wait for the time to pass, and send `eod` (admins only) to run the follow-up immediately instead of waiting for `EOD_TIME`.

## 8. Assigning tasks

Anyone can assign a task:

```
@PA Agent assign UI fixes to @Ravi by Friday
@PA Agent assign the QA pass to me by tomorrow 3pm
assign release notes to Ravi Kumar            (in a 1:1 chat with the bot; deadline is optional)
```

- **Who:** best is an **@mention**. A plain name works if exactly one person with that name has talked to the bot or been mentioned before. `me` assigns to yourself.
- **When:** anything after **by** ("Friday", "EOD", "tomorrow 3pm", "30 Nov"), resolved in `TIMEZONE`. Tasks without a deadline are never nudged at EOD.
- **How the assignee hears about it:**
  - In a channel or group chat, the bot's confirmation @mentions them, which notifies them in Teams.
  - From a 1:1 chat with the bot, they get a DM, but only if they have messaged the bot before. Otherwise the bot tells you it couldn't reach them.
- Assigned tasks show up in their **mytasks** and get the same EOD follow-ups as ETAs. **tasks @Ravi** shows anyone's open tasks.

## 9. Weekly client-call reminders

Set up a call once, preferably in the project's channel or chat:

```
@PA Agent addcall Acme weekly sync every Tuesday 4pm with @Ravi @Priya
```

- `CALL_REMIND_MINUTES` (default 30) before every occurrence, **you and the people listed get a DM** with a short brief:
  - open tasks from the chat or channel where you ran `addcall`, with overdue ones flagged,
  - what was closed since the last call.

  If you run `addcall` in a 1:1 chat with the bot, the brief shows the attendees' open tasks instead.
- Times can be `4pm`, `4:30 pm`, `16:00` or `9.30am`. A bare `4` means 4 PM.
- **calls** lists every call with its id. **removecall 3** removes one; only the person who added it, or an admin, can do that.
- People only get reminder DMs once they've sent the bot **hi** in a 1:1 chat. `addcall` tells you who can't be reached yet.

## 10. MOMs (minutes of meeting)

**Before the meeting:**
1. Add the bot to the meeting: open the meeting → **Apps / +** → *PA Agent*. You can also add it to the meeting chat.
2. The organizer must **approve the permissions** Teams asks for when adding it. These are reading the meeting's details and its transcript, for that meeting only. No tenant admin is needed.
3. Turn on **transcription** during the meeting (**More → Record and transcribe → Start transcription**). Without a transcript there are no minutes.

**After the meeting:**
- When the meeting ends, the bot checks for the transcript every 5 minutes. Teams usually publishes it within a few minutes.
- When the transcript is ready, Claude (Sonnet) writes the **summary, decisions and action items**.
- The bot **DMs the minutes** to:
  - every member of the meeting chat who has messaged the bot 1:1,
  - everyone in `PA_ADMIN_IDS`.

  Set `MOM_RECIPIENTS=admins` to send them to admins only.
- Action items whose owner is someone the bot knows become **tasks** with the usual EOD reminders (`done <id>` closes them). Others, such as client-side owners, are listed in the minutes but not tracked.
- To get the minutes immediately, type **@PA Agent mom** in the meeting chat after the meeting. If the minutes already exist, you get a copy.
- If no transcript appears within `MOM_GIVE_UP_HOURS` (default 3), the admins get a DM saying so. So does whoever asked with `mom`.

**First time:** after this update, rebuild the app package (`python scripts/build_app_package.py`) and upload it again. The version changed to 0.2.0 and the command menu now lists the new commands.

## Local demo without Teams (Agents Playground)

Microsoft 365 Agents Playground is a local Teams-style chat window that talks to the bot on `localhost`. It needs no bot registration and no IT approval, which makes it handy for demos and for trying commands.

1. Leave `CLIENT_ID` and `CLIENT_SECRET` empty and set `DEV_ALLOW_UNAUTHENTICATED=true`. The bot ignores this switch whenever real credentials are set.
2. Start the bot in Docker. The bot replies to the Playground at `localhost:56150`, which inside the container is the container itself, so `scripts/playground_forward.py` forwards that port to the host:
   ```bash
   docker run -d --name pa-demo -p 3978:3978 --env-file .env -e DEV_ALLOW_UNAUTHENTICATED=true \
     -v "$PWD/scripts:/scripts" --entrypoint sh teams-pa-agent-bot \
     -c "python /scripts/playground_forward.py 56150 & exec python -m pa_agent"
   ```
3. Run `npx @microsoft/m365agentsplayground@0.2.30 -e http://localhost:3978/api/messages -c msteams` and open http://127.0.0.1:56150.

What the Playground can't show:
- **Messages that don't address the bot.** It only forwards messages in the 1:1 chat or with an @mention, so send ETAs that way.
- **Proactive messages** (EOD DMs and summaries, call reminders, MOMs). The SDK needs real bot credentials to start a conversation, so `eod` reports these as failed there. They need real Teams.

## Troubleshooting

- **No reply in Teams:** check `docker compose logs bot` and the ngrok inspector. A 401 usually means a wrong `CLIENT_ID`/`CLIENT_SECRET`/`TENANT_ID`. No request at all means the endpoint URL in the bot registration doesn't match your ngrok domain.
- **"Upload a custom app" is missing:** IT hasn't enabled custom app upload for you yet.
- **`aicheck` fails with an auth error:** regenerate the token with `claude setup-token` and make sure the Agent SDK credit is claimed.
- **ETAs in a channel are ignored:** the bot only sees un-mentioned channel/group messages if the team/chat owner approved its read permission when adding it. Check `docker compose logs bot` for "Captured ETA" lines. Run with `LOG_LEVEL=DEBUG` to see what Claude extracted from each candidate message.
- **No EOD summary:** your ID must be in `PA_ADMIN_IDS` and you must have DMed the bot at least once. The bot logs "Admin ... has never messaged the bot 1:1" otherwise.
- **No minutes after a meeting:** check `docker compose logs bot` for "Meeting ended". If that line is missing, the bot wasn't in the meeting, or the organizer skipped the permission approval: remove the app from the meeting and add it again. "Graph refused access" means the transcript permission wasn't approved. "no transcript yet" until the give-up time means transcription wasn't turned on.
- **Updating the bot:** `git pull && docker compose --profile tunnel up -d --build`. The data in `./data` is kept, and new database columns are added automatically at startup.
- **Running the tests:** `docker compose run --rm test`.
