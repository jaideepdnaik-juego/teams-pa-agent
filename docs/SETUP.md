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

## Troubleshooting

- **No reply in Teams:** check `docker compose logs bot` and the ngrok inspector. A 401 usually means a wrong `CLIENT_ID`/`CLIENT_SECRET`/`TENANT_ID`. No request at all means the endpoint URL in the bot registration doesn't match your ngrok domain.
- **"Upload a custom app" is missing:** IT hasn't enabled custom app upload for you yet.
- **`aicheck` fails with an auth error:** regenerate the token with `claude setup-token` and make sure the Agent SDK credit is claimed.
- **Updating the bot:** `git pull && docker compose --profile tunnel up -d --build`. The data in `./data` is kept.
