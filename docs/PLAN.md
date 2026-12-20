# Plan and design

Agreed with Roshaan on 2026-12-20/21. Superseded parts of the first draft
(a VPS with docker compose, Telegram alerts, 360dialog first, Claude for
sentiment) are gone from this file; git history has them.

## Decisions

| Question | Decision | Why |
|---|---|---|
| WhatsApp provider | **YCloud Free** | forwards staff echoes, the 6-month history and disconnect events to our webhook, signed, at no cost. Its gap: no address-book sync (names come from profiles) |
| Hosting | **Vercel Pro** (already paid) for the code, **Supabase Free** (own organisation, Mumbai) for the database | no server to run; Pro allows commercial use and a per-minute cron |
| Alerts | **Web Push to an installable web app** | free, no Firebase, no app store; works on Android and on iPhones (iOS 16.4+, from the home screen) |
| Staff sign-in | **the retail system's existing Clerk instance** | one account per person; removing someone in Clerk locks them out of both |
| Where | `watch.stuffeez.pk` | same root domain as the retail app, which a production Clerk instance needs |
| Instagram | **after WhatsApp works** | needs Business Verification and probably App Review (days) |
| Sentiment, later | **OpenAI** | Roshaan's choice; the stored data does not depend on the model |
| Who gets the 2-minute alert | decided later | everyone with the app for now; on-shift routing could read the retail roster |

## Separate from the retail system

The watchdog has its own Vercel project and its own Supabase database, joined to
the retail system (`serp`) only at the edges:

- **Load.** The history import arrives as thousands of webhooks within minutes,
  each a write. The retail database already stopped answering once
  (2026-12-02); this traffic stays away from the till.
- **Data.** Customer message text is the most sensitive data either system will
  hold; it lives in its own database with its own retention.
- **Failure.** If the watchdog breaks, the shop still sells.

Shared on purpose: **Clerk** (one login). Later, if wanted: the retail
roster (alert whoever is on shift) and "orders for this phone number" (revenue
at risk from slow replies), each a small read-only endpoint on `serp`.

## How it works

1. YCloud POSTs a signed webhook to `/webhooks/whatsapp`. The function checks
   the signature on the raw bytes, stores the body (committed first), processes
   it at once and answers 200. A failure leaves it pending for the next tick.
2. Processing turns any provider's payload into one message model, stores
   messages once (unique on message id), and **rebuilds that conversation's waits
   from its whole timeline**, so late, duplicated or out-of-order webhooks cannot
   corrupt the state.
3. Vercel Cron calls `/api/cron/tick` every minute: retry failed events, decide
   alerts (`chatwatch/sla.py`), send them as Web Push, run retention every 6 hours.
4. The staff app (`/`) signs in with Clerk, calls `/api/*` with the Clerk session
   token (checked against Clerk's keys on the server), shows the waiting list and
   the numbers, and subscribes the phone for notifications.

**Rules** (dependency-free modules, tested): consecutive customer messages are
one wait from the first; the first staff message ends it; staff follow-ups and
staff-initiated messages answer nothing; reactions, edits and deletes neither
open nor close a wait; the clock only runs during opening hours; nobody is
alerted while closed; the history import is never alerted on; a wait open over
72 h is "given up", not alerted again; each alert level is sent once per wait;
staff at 2 min, manager at 10 min (alerts go out within the minute after,
because the cron runs once a minute).

## Data model (Supabase)

```
raw_events          every webhook body as received; also the retry queue
conversations       one per customer per inbox; cached state and waiting_since
messages            both directions, unique (channel, external_id); text optional and retention-limited
waits               derived: started, answered, response time (wall clock and open hours), out of hours
identity_links      WhatsApp phone and username id (BSUID) -> one customer
contacts            names (address book, Instagram usernames)
alerts              what was delivered and when (de-duplication)
account_events      disconnects, history progress
staff               Clerk user id, name, role (staff | manager), status (pending | active | removed)
push_subscriptions  each phone's Web Push endpoint
kv, worker_heartbeat, schema_migrations
```

Every table has row-level security and no grants for Supabase's `anon` and
`authenticated` roles: the publishable key opens nothing.

## Later phases (designed for, not built)

**Replies from the app.** Through YCloud's send API (`messages.sent_via = 'api'`
is in the schema). Meta charges $0.015 per message after 1,000 free a month;
replies typed in the Business app stay free.

**Sentiment and intent (OpenAI).** Message text is stored now because the
history import happens once. Later: an `analysis_runs` table (conversation,
model, prompt version, JSON result) filled nightly through OpenAI's Batch API.
Before trusting any model, hand-label 300–500 of our own conversations (English,
Urdu, Roman Urdu) and measure. Remove phone numbers and payment details before
sending text out. Meta's terms (§4.7) forbid using WhatsApp data to train models;
calling an API that does not train on API data is fine.

**AI-drafted replies.** Draft-and-approve: the model drafts, grounded in Shopify
order and stock data through tools (prices never from the model), and the app
opens `https://wa.me/<number>?text=<draft>` so staff send it from the Business
app for free. Auto-send only later, for narrow questions, with a human hand-off.

**Calls.** The WhatsApp Calling API does not work on coexistence numbers, and
calls answered on the phone leave no trace. Decide after phase 1 shows how much
is being missed.
