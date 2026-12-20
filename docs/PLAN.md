# Plan and design

## Separate deployment or part of the retail system?

**Separate deployment, joined to the retail system (`serp`) at the edges.**

Why not inside `serp`:

- **The till must not feel it.** `serp` runs on Vercel against a Supabase
  database on a ~0.5 GB compute that already stopped answering for over an hour
  once (2026-12-02, an unswept `job_runs` table). The WhatsApp history import
  arrives as many 3 MB webhooks within minutes; every message is a write, and the
  watchdog keeps message text and raw payloads. None of that load or data belongs
  beside the point of sale.
- **It needs a process that never sleeps.** The SLA clock ticks every 30 s and
  webhooks must be answered in under 5 s; `serp`'s scheduler is a Cloudflare
  Worker on a one-minute cron that triggers serverless functions. A long-running
  worker on a $5 VPS is the natural shape here and an awkward one on Vercel.
- **Different data, different retention.** Customer message text is the most
  sensitive data either system will hold; keeping it in its own database with
  its own retention sweep keeps the blast radius small and the rules simple.
- **Failure isolation both ways.** If the watchdog is down, the shop sells; if
  `serp` is mid-migration, the watchdog still pages.

Where they meet (phase 2, nothing built yet):

1. **`GET /api/summary`** (built, basic auth) — the figures `serp`'s dashboard
   or Teddy can show ("3 chats waiting, median reply 4 min today").
2. **Who is on shift** — `serp` already has the roster (`15-staff`). The
   watchdog will read a small read-only endpoint from `serp` to send the 2-minute
   alert to whoever is on shift instead of one fixed Telegram group.
3. **Customer matching** — `serp` mirrors Shopify customers and orders. Rather
   than a second Shopify integration, `serp` exposes "orders for this phone
   number" and the watchdog stores the match, which is what measuring revenue lost
   to slow replies needs.
4. **One sign-in later** — once the dashboard is worth opening daily, its page
   can move into `serp` (staff already sign in there through Clerk) and read the
   JSON API; ingestion stays here.

## Provider choice

**YCloud Free** first: it forwards echoes, the history import and disconnect
events to our own webhook at no cost. Its gap is the address-book sync, which
only affects how names appear in alerts (profile names and the last four digits
still work). **360dialog Regular (€49/month)** is the fallback if anything fails
in the spare-SIM test — the code already speaks both, switched by `WA_PROVIDER`.
Switching later means disconnecting the number and onboarding again; the history
import can only be requested once per onboarding.

## Stack

| Part | Choice | Why |
|---|---|---|
| Web | FastAPI + uvicorn | async request body for signature checks; small |
| Database | PostgreSQL 17 | your default; `FOR UPDATE SKIP LOCKED` makes a job queue without Redis |
| Queue | the `raw_events` table | one thing fewer to run; the raw store and the queue are the same rows, so replay is "set status back to pending" |
| Worker | one Python process | drains the queue, runs the 30 s SLA tick, retention, Instagram token upkeep |
| Alerts | Telegram Bot API behind an `AlertSender` interface | fastest to ship; Firebase push is another class |
| Dashboard | server-rendered Jinja2, auto-refresh, basic auth | no build step, works on a phone |
| Deploy | docker compose (db, web, worker, Caddy for HTTPS) | one small VPS |

## Data model

```
raw_events      every webhook body as received; the job queue (status, attempts, available_at)
conversations   one per customer per inbox; cached state: idle | waiting | answered, waiting_since
messages        both directions; unique (channel, external_id) = idempotency
                text (optional, retention-limited), media id/mime, reply_to, origin live|history
waits           derived episodes: started_at, answered_at, response_seconds,
                business_response_seconds, out_of_hours, origin, answer_type
identity_links  WhatsApp phone and BSUID aliases -> one customer key
contacts        names: the shop's address book (WhatsApp), @usernames (Instagram)
alerts          what was delivered, when (dedupe for staff/manager; keys for summary/silence/account)
account_events  disconnects, history progress/refusal
kv              refreshed Instagram token, poller high-water mark
```

**The core idea:** waits are *derived* from the whole message timeline sorted by
the messages' own timestamps, and rebuilt whenever a message arrives. Duplicates
and out-of-order delivery therefore cannot corrupt the state, and the history
import goes through the same code as live traffic.

Rules (in `chatwatch/waits.py` and `chatwatch/sla.py`, both dependency-free):
consecutive customer messages are one wait from the first; the first staff
message ends it; later staff messages and staff-initiated messages answer
nothing; reactions, edits and deletes neither open nor close a wait; the clock
only runs during opening hours; nobody is paged while closed; history waits are
never paged; a wait open more than 72 h is "given up", not paged again; an alert
counts for a wait if it was sent after the wait began.

## Testing without the real number

1. **Unit tests** on the rules and every payload format (recorded/sample
   payloads from the providers' own docs) — no network, no database.
2. **Integration tests** against a throw-away PostgreSQL in Docker: the whole
   pipeline from raw event to alert, including duplicates, out-of-order echoes,
   username-only payloads, the history import, the opening summary and
   disconnects.
3. **`scripts/replay.py`** posts signed fixtures or generated scenarios
   ("a customer asks and nobody answers") at a running server, so the dashboard
   and the dry-run alerts can be watched end to end.
4. **360dialog sandbox** (optional) to prove the public URL and TLS work with a
   real provider sending real inbound webhooks.
5. **Spare SIM** on the WhatsApp Business app, onboarded through YCloud, for the
   real echoes, history and disconnect behaviour — see the README's test plan.
   The Stuffeez number is connected only after every step there passes.

## Later phases (designed for, not built)

**Phase 2 — act on it.** Replies from the dashboard through the provider's send
API (`messages.sent_via = 'api'` is already in the schema; Meta charges
$0.015/message after 1,000/month). Assignment: an `assignments` table keyed by
conversation; alerts go to the assignee first. Shopify match through `serp`
(above) into a `customer_links` table; "revenue at risk" = open orders of
customers whose wait breached. Push alerts: implement `AlertSender` for FCM; the
`/api/summary` JSON is the app's data source. Download media on arrival (URLs
expire in minutes) if voice notes are to be transcribed.

**Phase 3 — calls.** ⚠ The WhatsApp Calling API does not work on coexistence
numbers, and calls answered on the phone leave no trace. Options: (a) keep calls
on the phone and accept they are invisible; (b) move the number off the app to
the Cloud API only (staff then reply from a web inbox, every reply billable); (c)
a second, API-only number for calls. Decide after phase 1 shows how many chats
are being missed.

**Sentiment and intent.** Store text now (`STORE_MESSAGE_TEXT=true`, retention
configurable) because the history import happens once. Later: an
`analysis_runs` table (conversation, model, prompt version, JSON result,
confidence) filled nightly through the Claude Message Batches API — `claude-opus-5-5`
by default, or `claude-haiku-5-5` if it holds up on a hand-labelled evaluation set
of 300–500 of our own conversations (it is 40× cheaper per token). Redact numbers
and payment details before sending, and do not use the data to train models
(Meta terms §4.7).

**AI replies.** Draft-and-approve first: the model drafts using tools that read
Shopify order status and stock (prices never from the model), staff review, and
the dashboard opens `https://wa.me/<number>?text=<draft>` so the reply is sent
from the Business app for free. Auto-send only later, only for narrow questions
(order status, delivery time, COD policy), always with a human hand-off, never
using the Instagram `HUMAN_AGENT` tag for bot messages.
