# Chat watchdog (Stuffeez)

Watches the shop's WhatsApp (and later Instagram) inbox, knows when a customer
is waiting for a reply, and buzzes staff phones when a chat has waited too long
(and the manager when it waits longer). Staff see who is waiting in an app on
their phone. **It never sends anything to customers.**

- What was researched, and what contradicted the original brief: [`docs/RESEARCH.md`](docs/RESEARCH.md)
- Design, data model and later phases: [`docs/PLAN.md`](docs/PLAN.md)

```
WhatsApp Business app ──(coexistence)── YCloud ──signed webhook──┐
                                                                 ▼
          Vercel (one Python function, Mumbai)          Supabase Postgres (free, Mumbai)
          ├ /webhooks/whatsapp   store, process at once ──►  messages, waits, staff
          ├ /api/cron/tick       every minute: alerts ──► Web Push ──► staff phones
          ├ /api/cron/alerts     only when an alert is due ◄── pg_cron checks every 10 s
          ├ /api/*               the staff app's data (Clerk sign-in)
          └ /                    the staff app (installable to the home screen)
```

Costs: Vercel Pro (already paid), Supabase free, YCloud free, Web Push free,
Clerk the existing instance. Meta charges nothing while nothing is sent.

## What is where

| | |
|---|---|
| `chatwatch/waits.py`, `sla.py`, `business_hours.py` | the rules: what a wait is, who is alerted when, opening hours. No dependencies, fully tested |
| `chatwatch/normalise/` | YCloud, 360dialog/Meta and Instagram payloads into one message model |
| `chatwatch/store.py` | the raw-event queue, messages, waits rebuilt from each chat's timeline, retention |
| `chatwatch/worker.py` | `tick()`: what runs every minute |
| `chatwatch/fastclock.py` | the 10-second alert clock: when the next alert is due, and the alerts-only endpoint the database calls |
| `chatwatch/deliveries.py`, `web_speed.py`, `static/alerts-sw.js` | each phone's receipts (shown, tapped), a chat's alert timeline, the Speed view, the timed test alert |
| `chatwatch/texnity.py` | Texnity's webhooks, captured and not yet read |
| `chatwatch/ig_dedupe.py` | one Instagram message stored once from the webhook and the inbox poll; `python -m chatwatch.ig_dedupe` tidies old copies |
| `chatwatch/push.py`, `team.py`, `clerk_auth.py` | Web Push, the staff list and approvals, Clerk token checks |
| `chatwatch/web.py`, `api/index.py`, `vercel.json` | the HTTP surface and its Vercel wiring |
| `chatwatch/static/` | the staff app (plain HTML/JS, no build step), in `serp`'s design language |
| `migrations/` | SQL, applied with `python -m chatwatch.migrate` |

## Setting it up (in this order)

### 1. Supabase: done
A free organisation with the project `stuffeez-watchdog` in Mumbai. The tables
were created with `python -m chatwatch.migrate` (it uses `DIRECT_URL`). Every
table is closed to Supabase's public Data API (row-level security, no grants):
only the server, connecting as the owner, can read them.

**Still to do:** reset the database password to a generated one
(Project Settings → Database), then update `DATABASE_URL`/`DIRECT_URL` in
`.env` and in Vercel.

### 2. Vercel project
1. Vercel → **Add New → Project** → import `roshaanmehar/stuffeez-watchdog`.
   Framework preset: **Other**. Leave build settings empty.
2. **Settings → Environment Variables**: open `.env.vercel` (in the project
   folder on this PC, never committed), fill the lines marked TODO, and paste
   the whole file into the box (Vercel accepts a pasted .env). Production environment.
   - `CLERK_PUBLISHABLE_KEY`: copy `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` from the
     retail project's Vercel settings. It must be the `pk_live_` one.
   - `MANAGER_CLERK_IDS`: your user id from the Clerk dashboard (production
     instance → Users → you → `user_…`).
   - `WA_BUSINESS_NUMBERS`: the test number, e.g. `923001234567`.
   - `BUSINESS_HOURS`: the shop's hours, e.g. `mon-sat 11:00-22:00; sun 13:00-21:00`.
3. **Settings → Domains** → add `watch.stuffeez.pk` and create the DNS record
   Vercel shows (a CNAME to Vercel) where `stuffeez.pk`'s DNS is managed.
4. **Deploy.** Check `https://watch.stuffeez.pk/healthz` — it says
   `tick_seconds_ago` once the cron has run (within a minute or two).
   Cron runs show under the project's **Settings → Cron Jobs**.

### 3. Sign in and approve yourself
Open `https://watch.stuffeez.pk` on your phone (Chrome on Android, Safari on
iPhone), sign in with your Stuffeez account. Because your id is in
`MANAGER_CLERK_IDS` you land straight in as a manager.
- Android: Chrome menu → **Install app** (or Add to Home screen).
- iPhone (iOS 16.4+): Share → **Add to Home Screen**, then open it *from the home screen*.
Then **Me → Turn on** alerts → **Send a test**. The notification should arrive in seconds.

### 4. Test with fake messages before any real number
With a temporary `WA_SIGNING_SECRET` in Vercel (any `whsec_…` string you make
up, and the same in your local `.env`):
```bash
REPLAY_URL=https://watch.stuffeez.pk python scripts/replay.py scenario waiting
```
Within ~3 minutes (open hours only) your phone gets the staff alert, and the
chat shows under **Waiting**. **Handled** closes it. Delete these test chats
afterwards in the Supabase table editor if you like.

### 5. YCloud and the test number
1. YCloud → **Developers → Webhooks → Add endpoint**:
   `https://watch.stuffeez.pk/webhooks/whatsapp`, events
   `whatsapp.inbound_message.received`, `whatsapp.smb.message.echoes`,
   `whatsapp.smb.history`, `whatsapp.business_account.updated`,
   `whatsapp.phone_number.quality_updated`. Put its `whsec_…` secret into
   Vercel's `WA_SIGNING_SECRET` and **redeploy**.
2. Only then: YCloud → connect an existing **WhatsApp Business App** number
   (coexistence) → log in with Facebook, pick the Stuffeez portfolio → on the
   phone, scan the QR code → choose **Share chat history** → keep the app open
   until **Numbers → Health** shows history at 100 %. The history is sent once,
   within 24 hours of connecting; it cannot be asked for again.
3. Before connecting: WhatsApp Business up to date, **two-step verification off**,
   not linked to Meta Business Suite's inbox or Meta's Business AI, no WhatsApp
   for Windows (replies sent from it are invisible to the watchdog).

### 6. Staff
Each person opens the link, installs it, signs in with their Stuffeez account
and types their name. They wait as *pending* until a manager approves them in
**Team** (as staff or manager). Then **Settings → Turn on alerts**. Staff get the
2-minute alert, again every 3 minutes until somebody taps **On it** (on the
notification or in the app), loud from 8 minutes; managers get the 10-minute
escalation, the opening summary and connection problems. Managers change the
timings, opening hours and holidays in **Settings**; the environment variables
are only the defaults.

**On it** stops the repeats for everybody and shows who took the chat. Opening
the chat in WhatsApp from the app counts as On it. Tapping a chat shows the
whole conversation with the full number; pictures and voice notes play in the
app (fetched from YCloud when tapped, not stored). WhatsApp has no link to a single
message, so **Open in WhatsApp** opens the chat (in WhatsApp Business on Android).

For alerts to ring through silent mode on Android: long-press an alert, tap the
settings icon, and turn on *Override Do Not Disturb* with a loud sound. A web
app cannot pick its own ringtone; a real siren needs the native app (later).

**How fast**: each phone tells the server when an alert is on screen and when
it is tapped. **Settings → Send a test alert** says how many seconds this phone
took; a chat's **Alert timeline** shows customer wrote, reached Chats, each
alert and each phone, On it and the reply; managers see every phone's typical
and slowest time in **Team → Alert speed**, with the fix for a phone that
misses alerts or gets them late.

### 7. The 10-second clock
Vercel's cron runs once a minute, so on its own a 2-minute alert lands between
2 and 3 minutes. Migration `012` has the database check every 10 seconds
whether an alert is due (one row, free) and call the app only then. Once the
migrations are applied:
1. Make a long random secret and set it in Vercel as `ALERTS_POKE_SECRET`; redeploy.
2. In Supabase's SQL editor, store the address and the same secret in Vault:
   ```sql
   select vault.create_secret('https://watch.stuffeez.pk/api/cron/alerts', 'chatwatch_alerts_url');
   select vault.create_secret('<the ALERTS_POKE_SECRET value>', 'chatwatch_alerts_secret');
   ```
3. **Team → Alert speed** then shows when the clock last ran. Until both steps
   are done the check runs and does nothing; the minute tick still sends everything.

### 8. WhatsApp through Texnity (capture only)
Set `TEXNITY_WEBHOOK_TOKEN` in Vercel (at least 24 random characters) and
redeploy, then give Texnity the webhook address
`https://watch.stuffeez.pk/webhooks/texnity/<that value>` with every message
and chat event on. What arrives is kept unread; managers see the counts, event
names, header names and each event's shape (values left out) in **Settings**.
The WhatsApp reader for Texnity is written from those shapes.

## Test plan with the test number

| # | Do | Expect |
|---|---|---|
| 1 | Connect the number, share history | Health shows history %; **Numbers → Before the watchdog** fills |
| 2 | From another phone, send "hi" | It appears under **Waiting** within seconds |
| 3 | Wait past 2 min (open hours) | A staff notification with the message; again at 5 and 8 min (8 is loud) |
| 3a | Tap **On it** on the notification | The repeats stop; the app shows who is on it |
| 4 | Wait past 10 min, nobody on it | One manager notification |
| 5 | Reply from the Business app | The chat leaves **Waiting**; its response time is counted |
| 6 | Customer sends 3 messages, staff answer with 2 | One wait, from the first message to the first reply |
| 7 | Reply from WhatsApp Web (linked device) | Counts as answered |
| 8 | Reply with a voice note only | If it does not count (no echo from Meta), **Handled** closes it |
| 9 | Customer reacts 👍 | Nothing opens |
| 10 | Message outside opening hours | Nothing at night; one summary at opening; alert 2 min after opening if still unanswered |
| 11 | Phone offline 10 min, customer messages | The message arrives at once (it goes to the API, not the phone) |
| 12 | Calls, catalogue, labels, quick replies in the app | Still work on the phone |
| 13 | In the app: Settings → Account → Business Platform → Disconnect | Manager notification "disconnected" |
| 14 | Settings → Send a test alert, on each phone | "Shown on this phone after N s" within seconds; the phone appears in **Team → Alert speed** |
| 15 | With the 10-second clock set up, wait past 2 min | The alert lands by about 2:15, not up to 3:00; the chat's **Alert timeline** shows each phone |

## Local development

```bash
py -3.12 -m venv .venv && .venv/Scripts/python -m pip install -r requirements-dev.txt
docker compose up -d db
docker compose exec db psql -U chatwatch -c "create database chatwatch_test"   # once
.venv/Scripts/python -m pytest
```
The rule and payload tests need nothing; the database tests use
`TEST_DATABASE_URL` (default `postgresql://chatwatch:chatwatch@127.0.0.1:5434/chatwatch_test`)
and skip without it. Use `127.0.0.1`, not `localhost`: on Windows `localhost`
tries IPv6 first and stalls against Docker's IPv4 port. The suite never reads
your `.env`.

To run the app locally against the Docker database, with the retail system's
Clerk **development** key (works on localhost):
```bash
CHATWATCH_NO_DOTENV=1 DATABASE_URL=postgresql://chatwatch:chatwatch@127.0.0.1:5434/chatwatch \
  CLERK_PUBLISHABLE_KEY=pk_test_... .venv/Scripts/python -m uvicorn chatwatch.web:app --port 8010
python -m chatwatch.worker    # the clock, locally (instead of Vercel Cron)
```

**Push keys**: already generated into `.env.vercel` (VAPID, P-256). Keep them:
changing them unsubscribes every phone, and each would have to turn alerts on again.

**Design**: the staff app uses the retail app's (`serp`) design language
exactly: its colour tokens (light and dark, the same `stuffeez-theme` cookie),
Onest and IBM Plex Mono, Solar Linear icons, the wordmark and the home-screen
icons, all copied from `serp`. `chatwatch/static/app.css` names the `serp` files
each part comes from; when `serp` changes, copy the change across.

## Personal data

- Message text is stored only when `STORE_MESSAGE_TEXT=true` and erased after
  `MESSAGE_TEXT_RETENTION_DAYS`; raw webhook bodies after
  `RAW_EVENT_RETENTION_DAYS`; messages after `MESSAGE_RETENTION_DAYS`. 0 keeps
  forever, which is what the shop chose on 2026-12-27 for both message settings.
- AI replies (`chatwatch/replies/`) send a turn and the recent chat to OpenAI
  with `store: false`, and look orders up in Shopify under the chat's WhatsApp
  number; the privacy page says so. The AI's decisions and replies are kept in
  `ai_runs`, nothing of a message is logged.
- Logs never contain message bodies, only ids, sizes and counts.
- Notifications pass through Google's or Apple's push service, encrypted for
  each phone. They carry the customer's name, the last four digits of the
  number and, while `NOTIFY_WITH_TEXT=true`, the customer's latest message.
- The app shows the conversation, to approved staff only.
- A phone's receipts (shown, tapped) carry no message, only times and which
  phone; they go with the alerts after `MESSAGE_RETENTION_DAYS`.
- Texnity's webhooks are kept exactly as sent for `RAW_EVENT_RETENTION_DAYS`.
  The four message events are processed into chats; any other event is kept
  unprocessed, and nobody sees its content in the app.
