# Three lanes, built at the same time

Agreed with Roshaan on 2026-12-23: stage 1 (alerts), stage 2 (analysis) and
stage 3 (replies) are built in parallel, each in its own git worktree, ordered
by what can be done first rather than by number.

| Lane | Folder | Branch | Test database | Migrations | Local port |
|---|---|---|---|---|---|
| 1: Alerts | `R:/Code/EXTRA/SCUS-1-ALERTS` | `lane-1-alerts` | `chatwatch_test_1` | `010`–`019` | 8001 |
| 2: Analysis | `R:/Code/EXTRA/SCUS-2-ANALYSIS` | `lane-2-analysis` | `chatwatch_test_2` | `020`–`029` | 8002 |
| 3: Replies | `R:/Code/EXTRA/SCUS-3-REPLIES` | `lane-3-replies` | `chatwatch_test_3` | `030`–`039` | 8003 |

`R:/Code/EXTRA/SCUS` stays on `phase-1-watchdog`, the branch every lane merges
into. Migrations `006`–`009` are kept for fixes made there directly.

## Rules every lane keeps

1. **Discuss before building.** Start with findings, a plan in terms of what a
   person will be able to do afterwards, and the questions that are Roshaan's
   to answer. Then wait. A pasted brief is not a decision.
2. **Nothing live without Roshaan's go-ahead.** No lane deploys, pushes, runs
   a migration on the live Supabase database, or changes settings in Vercel,
   Meta, YCloud, Texnity or Shopify by itself.
3. **Never copy the main folder's `.env` into a lane.** It holds production
   credentials. A lane's `.env` points at its own local database only.
4. **Real customer messages stay on the server.** Build and test on made-up
   chats. Do not pull production messages onto this machine, not even "just to
   look". Analysis and drafts run on real data only once deployed.
5. **New code goes in new files.** Follow `chatwatch/web_more.py`: a module
   with a `register(app, …)` function, plugged in with one line. The shared
   files (`web.py`, `worker.py`, `static/app.js`, `index.html`, `app.css`,
   `sw.js`) get only the lines that plug a new part in, so merges stay small.
6. **Use your own migration numbers** from the table, never another lane's.
   The runner applies any unapplied file in name order, so lanes can merge in
   any order as long as no two names clash.
7. **Tests use your own database.** Each lane has a git-ignored `.env.test`
   naming it, and `tests/conftest.py` reads it. Start the shared database
   container from the main folder only, never from a lane, or a second
   container fights for the port:
   `docker compose -f R:/Code/EXTRA/SCUS/docker-compose.yml up -d db`.
   Run the suite with `.venv/Scripts/python -m pytest -q`.
8. **Look like serp.** Any screen uses serp's fonts, Solar icons and colour
   tokens exactly (read-only from `R:/Code/EXTRA/serp`, by absolute path; never
   `cd` into it or change its branch). The current static files already do.
9. **Commits** follow the `house-rules` skill: sections 1, 2 and 8 (dated with
   `commit-date.sh`, no attribution lines, one sentence about the system).
10. **Merging:** into `phase-1-watchdog` one lane at a time, lane 1 first,
    because the Texnity connection feeds the other two. The suite passes before
    a merge. A lane that needs another lane's merged work rebases onto
    `phase-1-watchdog` and says so. Pushing (which deploys) is Roshaan's call.

## Lane 1: Alerts

Make sure a customer who is waiting gets somebody's attention quickly, then
roll the app out to the whole team.

What is live: every approved staff member (`role = staff`, all at once; see
`alerts.AUDIENCE`) is alerted 2 minutes into a wait, counted in opening hours;
it repeats every 3 minutes, turns loud at 8, and goes to managers at 10. On it
stops it. Push is sent with `Urgency: high`. The clock is Vercel's cron, once a
minute, so a 2-minute alert lands between 2 and 3 minutes.

To build:

- **WhatsApp through Texnity.** Texnity (the shop number's coexistence partner)
  offers webhooks: `message.received`, `message.sent` (optionally with agent
  details), `message.status_updated`, `message.failed`, `chat.opened`. First a
  capture-only endpoint that stores what arrives, then Roshaan registers it in
  Texnity, then a normaliser. To find out: whether replies typed in the
  WhatsApp Business app on the phone arrive as `message.sent`, the payload
  shape, and how Texnity signs it.
- **A 10-second clock**, e.g. Supabase `pg_cron` + `pg_net` calling the tick,
  with Vercel's cron kept as the fallback.
- **The cascade** (waits on Roshaan's answers).
- **Proof it is quick:** each phone's service worker reports when an alert is
  shown; the app shows, per alert, customer sent → received → shown on the
  phone → On it.
- **Fix:** Instagram messages are stored twice, once from the webhook and once
  from the inbox poll (different ids for the same message); the poll also
  pulls in older messages of a thread.
- **Rollout guide** for staff: install, sign in, approval, notifications,
  Android battery saving, iPhone home-screen install.

Open questions for Roshaan: who gets the first alert (everyone, one person on
duty then the rest, or split by channel); whether staff work shifts; how fast
the first alert should come.

## Lane 2: Analysis

Learn from every past chat: what customers ask for, how they feel, what turned
into an order, and how long they waited.

- **Instagram:** the API gives the text of only the latest 20 messages per
  chat. The full history is the account's "Download your information" export
  (Messages, JSON); build the importer for that format.
- **WhatsApp:** Roshaan wants WhatsApp data too. The history since July is in
  Texnity (one partner per number, so only Texnity got the shared history);
  Roshaan is asking Texnity for an export or API access himself. If the number
  ever moves from Texnity to YCloud, Meta shares up to 6 months of chat
  history at connection (it worked on the test number: 2,839 history events).
  From lane 1's Texnity webhooks on, every new message is captured anyway.
- **Analysis** with OpenAI (not Claude): per chat, the intent (price, stock,
  order status, complaint, return …), mood, whether it led to an order, the
  wait; and the most common questions, which become lane 3's answer bank.
  Names and numbers are stripped before anything leaves our server, the
  privacy page says so, and the cost is estimated before a full run.
- **A results screen** in the app, built to the dataviz method already used
  for Numbers.

Waiting on Roshaan: an OpenAI API key (he puts it in Vercel and the main
`.env` himself, never in chat); requesting the Instagram data download;
whether "Facebook" means the page's Messenger inbox or WhatsApp; what he most
wants to learn.

## Lane 3: Replies

The goal (Roshaan, 2026-12-23): AI replies to each customer on Instagram and
WhatsApp on the shop's behalf. This ends the first brief's rule that nothing
sends messages to customers, so nothing goes live without Roshaan's sign-off.

- **Rollout to agree with Roshaan:** what the AI may answer and when it hands
  over to staff (complaints, returns, anything uncertain), languages (Urdu,
  Roman Urdu, English), and stages such as shadow mode (it writes what it
  would send, nobody receives it), then automatic replies for narrow questions,
  then wider.
- **Cost of sending:** Instagram replies through the API are free. Every
  WhatsApp reply sent through an API is a service message: 1,000 a month free
  per number, then $0.015 each (since 2026-10-01; the shop used its 1,000 in
  November). Replies typed in the WhatsApp Business app are free, so a draft
  opened in the app with the text filled in costs nothing. Estimate the
  monthly cost of each option before building.
- **Order status** from Shopify, with a separate read-only token (a Stuffeez
  custom app with order read access; not serp's, the watchdog stays separate
  from serp apart from sign-in).
- **Later: sending.** WhatsApp through Texnity's API if it allows sending (to
  test), templates outside the 24-hour window; Instagram very likely needs App
  Review, which needs Business Verification. Meta allows business support
  bots, not general-purpose chatbots.

**Built on 2026-12-27/28** (`docs/REPLIES.md`): Texnity's webhook read into
WhatsApp chats (`030`), and AI replies on both channels (`031`,
`chatwatch/replies/`). Each channel is off, on trial or live. Replies go
out 30 seconds after the customer stops typing. Complaints, returns,
collaborations and anything unsure go to staff, and the AI stays out of a
chat for 8 hours after staff step in, or until it is marked done. Messages
are kept forever. Waiting on Roshaan: the Vercel settings listed in
REPLIES.md, the merge and deploy, then the trial.

## Costs, measured 2026-12-23

Roshaan wants running costs cut as far as possible. Today: Texnity Lite $20 a
month (templates and Shopify only, no inbox); Meta about $13 a month (877 paid
utility templates and 13 paid service messages in November at $0.015);
Instagram $0; the watchdog used $0.97 of Vercel's included credit from 4 to 22
December and 13 MB of Supabase Free's 500 MB. Any lane that adds a running
cost says how much before building it. In particular: lane 1's faster clock
must not call Vercel every few seconds (check due alerts in the database and
call the app only when one is due); lane 2 uses the cheapest model that passes
a quality check on a sample, through OpenAI's Batch API at half price; lane 3
counts WhatsApp API replies against the 1,000 free a month.
