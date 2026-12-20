# Chat watchdog (Stuffeez)

Watches the shop's WhatsApp and Instagram inboxes, knows when a customer is
waiting for a reply, tells staff on Telegram when a chat has waited too long
(and the manager when it waits longer), and shows response times on a
mobile-friendly dashboard. **It never sends anything to customers.**

- What was researched and what contradicts the original brief: [`docs/RESEARCH.md`](docs/RESEARCH.md)
- Design, data model, separate-vs-integrated decision, later phases: [`docs/PLAN.md`](docs/PLAN.md)

```
WhatsApp Business app ──(coexistence)── YCloud / 360dialog ──┐
Instagram app ─────────────────────────── Meta ─────────────┤ signed webhooks
                                                            ▼
                         web  (check signature, store raw event, answer 200)
                                                            │ raw_events = queue
                         worker (normalise → messages → waits → SLA tick → Telegram)
                                                            │
                         dashboard  /   (basic auth)        PostgreSQL
```

## Run it locally

Needs Docker Desktop and Python 3.12.

```bash
cp .env.example .env            # then fill in at least POSTGRES_PASSWORD and DASHBOARD_PASSWORD
docker compose up -d --build    # db, web on http://127.0.0.1:8000, worker
curl http://127.0.0.1:8000/healthz
```

With `ALERTS_ENABLED=false` (the default) alerts go to the worker log instead of
Telegram: `docker compose logs -f worker`.

### Tests

```bash
py -3.12 -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt     # bin/ instead of Scripts/ on Linux/macOS
docker compose up -d db
docker compose exec db psql -U chatwatch -c "create database chatwatch_test"   # once
.venv/Scripts/python -m pytest
```

The rules and payload tests need nothing; the `db` tests use
`TEST_DATABASE_URL` (default `postgresql://chatwatch:chatwatch@127.0.0.1:5434/chatwatch_test`)
and skip themselves when no database answers. Use `127.0.0.1`, not `localhost`:
on Windows `localhost` tries IPv6 first and hangs against Docker's IPv4 port.

### Replaying payloads

`scripts/replay.py` signs requests the way the configured provider does (it reads `.env`):

```bash
python scripts/replay.py scenario waiting                     # a customer asks, nobody answers
python scripts/replay.py scenario answered --after 90         # answered after 90 s
python scripts/replay.py scenario waiting --channel instagram
python scripts/replay.py tests/fixtures/ig_events.json --now  # a recorded payload, timestamps moved to now
```

To try the alert ladder quickly, set `SLA_STAFF_SECONDS=20`, `SLA_MANAGER_SECONDS=45`,
`SLA_TICK_SECONDS=5` and `BUSINESS_HOURS=mon-sun 00:00-24:00` in `.env`,
`docker compose up -d`, run `scenario waiting`, and watch the worker log.

### Exposing the webhook during development

Meta and the providers need a public HTTPS URL. A Cloudflare quick tunnel needs no account:

```bash
cloudflared tunnel --url http://127.0.0.1:8000
# prints https://<random>.trycloudflare.com — webhooks are <that>/webhooks/whatsapp and /webhooks/instagram
```

(`ngrok http 8000` works too.) The URL changes every run, so re-enter it at the
provider each time; for anything longer than an afternoon use the VPS.

## Deploy (one small VPS)

1. A VPS with Docker (1 vCPU / 1 GB is plenty), and a DNS record, e.g.
   `watchdog.stuffeez.pk`, pointing at it.
2. Copy the repository, `cp .env.example .env`, fill it in (strong
   `POSTGRES_PASSWORD` and `DASHBOARD_PASSWORD`, `DOMAIN`, `PUBLIC_BASE_URL`).
3. `docker compose --profile prod up -d --build` — Caddy obtains the TLS
   certificate for `DOMAIN` and proxies to the web container. PostgreSQL and the
   web port are bound to 127.0.0.1 only.
4. Back up the `pgdata` volume (`docker compose exec db pg_dump -U chatwatch chatwatch > backup.sql`, nightly by cron).
5. Point an uptime monitor at `https://<domain>/healthz` (503 when the worker stops).

## Onboarding checklist

### Telegram (5 minutes)

1. In Telegram, message **@BotFather** → `/newbot` → copy the token into `TELEGRAM_BOT_TOKEN`.
2. Create two groups ("Stuffeez chats" for staff, "Stuffeez escalations" for the manager) and add the bot to both.
3. Send any message in each group, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy each `chat.id` (groups start with `-100`) into `TELEGRAM_STAFF_CHAT_IDS` / `TELEGRAM_MANAGER_CHAT_IDS`.
4. Set `ALERTS_ENABLED=true` and restart the worker.

### WhatsApp through YCloud (recommended, free)

Before you start: the server is deployed and `https://<domain>/healthz` answers;
the phone has WhatsApp Business ≥ 2.24.17 with a camera; **two-step verification
is off**; the number is not connected to Meta Business Suite's inbox, Meta's
Business AI, or paid business broadcasts; the Meta Business Portfolio is owned by
Stuffeez with legal name, address, website and phone filled in.

1. Sign up at ycloud.com (Free plan) with the business account.
2. **Create the webhook first** — history is sent once and YCloud cannot replay it.
   Developers → Webhooks → Add endpoint: URL `https://<domain>/webhooks/whatsapp`, events
   `whatsapp.inbound_message.received`, `whatsapp.smb.message.echoes`,
   `whatsapp.smb.history`, `whatsapp.business_account.updated`,
   `whatsapp.phone_number.quality_updated`. Copy the endpoint secret (`whsec_…`)
   into `WA_SIGNING_SECRET`, set `WA_PROVIDER=ycloud` and `WA_BUSINESS_NUMBERS`, restart.
3. Channels → WhatsApp → connect an existing **WhatsApp Business App** number
   (coexistence) → log in with Facebook → choose the Stuffeez portfolio.
4. On the phone: WhatsApp Business shows a prompt → **scan the QR code** →
   on "Connect to the Business Platform" choose to **share chat history** → confirm.
5. Keep the app open until the history finishes (the dashboard's health line shows the %).
   The import must happen within **24 hours** of onboarding or the number has to be disconnected and onboarded again.
6. Re-link companion devices (up to 4): phone, WhatsApp Web, Mac app.
   **Do not use WhatsApp for Windows** — replies sent from it are invisible to the watchdog.

### WhatsApp through 360dialog (fallback, €49/month)

1. hub.360dialog.com → Add channel → Regular plan → enter the number → "Yes, Business App" → Meta pop-up → QR scan → share history.
2. Generate an API key (Channels → number → API settings) — shown once.
3. Set the webhook with a shared-secret header (`WA_WEBHOOK_TOKEN` = a long random string):
   ```bash
   curl -X POST https://waba-v2.360dialog.io/v1/configs/webhook \
     -H "D360-API-KEY: <key>" -H "Content-Type: application/json" \
     -d '{"url": "https://<domain>/webhooks/whatsapp", "headers": {"X-Chatwatch-Token": "<WA_WEBHOOK_TOKEN>"}}'
   ```
   Saving the webhook starts the history sync — do it within 24 h of onboarding.
4. `WA_PROVIDER=360dialog`; set `WA_SIGNING_SECRET` too if the Hub shows a platform/webhook secret.

### Instagram (API with Instagram Login)

1. developers.facebook.com → Create app → use case **"Manage messaging and content on Instagram"** → connect it to the Stuffeez business portfolio.
2. Instagram → **API setup with Instagram login** → add permissions
   `instagram_business_basic`, `instagram_business_manage_messages`.
3. **Generate access tokens → Add account** → log in as the shop's Instagram (Business or Creator, public).
   Copy the token into `IG_ACCESS_TOKEN` (optional: enables @usernames, refresh and polling).
4. Find the account id: `curl "https://graph.instagram.com/v27.0/me?fields=user_id,username&access_token=<token>"` → `IG_ACCOUNT_ID` = `user_id`.
5. **Configure webhooks**: callback `https://<domain>/webhooks/instagram`, verify token = `IG_VERIFY_TOKEN`
   → Verify and save → subscribe to `messages`, `message_echoes`, `message_reactions`, `messaging_postbacks`.
6. Subscribe the account:
   `curl -X POST "https://graph.instagram.com/v27.0/<IG_ACCOUNT_ID>/subscribed_apps?subscribed_fields=messages,message_echoes,message_reactions,messaging_postbacks&access_token=<token>"`
7. `IG_APP_SECRETS` = the **Instagram app secret** (shown under API setup with Instagram login) **and** the Meta app secret (App settings → Basic), comma-separated.
8. In the Instagram app: Settings → Messages and story replies → Message controls → Connected tools → **Allow access to messages** → on.
9. Complete **Business Verification** and switch the app to **Live**. Then test with an account that has *no role* on the app.
   If its DMs produce no webhook, either submit App Review for Advanced Access to
   `instagram_business_manage_messages` or set `IG_POLL_SECONDS=60` (experimental Conversations API poll).

## Spare-SIM test plan (before the Stuffeez number is touched)

Use a spare SIM with the WhatsApp Business app on a spare phone, a second phone
as "the customer", and the server deployed with `ALERTS_ENABLED=true` and real
Telegram groups. Seed the spare number with a few chats a day or more before, so
the history import has something in it (and so Meta sees enough activity).

| # | Do | Expect | Pass |
|---|---|---|---|
| 1 | Onboard the spare number through YCloud (steps above), share history | Dashboard health: history % rises to 100; baseline section fills; `account_events` has no HISTORY_DECLINED | ☐ |
| 2 | From the customer phone, send "hi" | Conversation appears under *Waiting now* within seconds | ☐ |
| 3 | Wait past 2 min (opening hours) | One staff Telegram alert; no repeat on later ticks | ☐ |
| 4 | Wait past 10 min | One manager alert | ☐ |
| 5 | Reply from the Business app on the phone | Chat leaves *Waiting now*; response time recorded | ☐ |
| 6 | Customer sends 3 messages in a row, staff answer with 2 | One wait, measured from the first message to the first reply | ☐ |
| 7 | Reply from **WhatsApp Web** (linked device) | Counts as answered | ☐ |
| 8 | Reply with a **voice note** only | Note whether it counts (echo or not); if not, the *Handled* button closes it | ☐ |
| 9 | Customer reacts 👍 to a reply | Nothing opens | ☐ |
| 10 | Customer messages outside `BUSINESS_HOURS` | No alert overnight; one opening summary at opening; staff alert 2 min after opening if unanswered | ☐ |
| 11 | Phone in flight mode 10 min, customer messages, then back online and reply | Inbound arrives at once (it goes to the API, not the phone); reply counts when it syncs | ☐ |
| 12 | Make a voice call, use the catalogue, labels, quick replies in the app | All still work on the phone (they are not available through the API, which is fine) | ☐ |
| 13 | Stop the worker (`docker compose stop worker`) for 5 min, then start it | `/healthz` 503 while stopped; queued events processed on start; no duplicate alerts | ☐ |
| 14 | In the app: Settings → Account → Business Platform → **Disconnect** | Manager alert "disconnected"; afterwards the silence alarm if nothing arrives | ☐ |
| 15 | Delete the spare channel in YCloud (Free plan has 2 channels) | — | ☐ |

Only when every row passes: onboard the Stuffeez number the same way, at a quiet
hour, with the app open, and confirm rows 1–5 with a staff member's own phone.

## Personal data

- Message text is stored only when `STORE_MESSAGE_TEXT=true` (needed later for
  sentiment analysis) and is erased after `MESSAGE_TEXT_RETENTION_DAYS`; raw
  webhook bodies after `RAW_EVENT_RETENTION_DAYS`; messages after
  `MESSAGE_RETENTION_DAYS`. The sweep runs every 6 hours.
- Application logs never contain message bodies, only ids, sizes and counts.
- Alerts carry the customer's saved/profile name and the last four digits of the
  number — never the message — unless `ALERT_SHOW_FULL_NUMBER=true`.
- The dashboard shows no message text.

## Configuration

Every setting is an environment variable; `.env.example` lists them all with
comments. After changing `BUSINESS_HOURS`, rebuild stored response times:
`docker compose exec worker python -c "from chatwatch.config import Settings; from chatwatch.db import connect; from chatwatch.store import recompute_all; s=Settings.from_env(); print(recompute_all(connect(s.database_url), s.hours))"`.
