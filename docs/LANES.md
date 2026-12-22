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
- **WhatsApp:** the history since July is in Texnity (one partner per number,
  so only Texnity got the shared history). Find out whether its API or an
  export can give it to us.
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

Help staff answer faster, and later answer some questions automatically.

- **First version: suggested replies.** In the chat screen, a draft reply staff
  check and send themselves. Nothing goes to a customer automatically; the
  brief's rule that nothing sends messages to customers stands until Roshaan
  ends it.
- **Order status** from Shopify, with a separate read-only token (a Stuffeez
  custom app with order read access; not serp's, the watchdog stays separate
  from serp apart from sign-in).
- **Later: sending.** WhatsApp through Texnity's API if it allows sending (to
  test), templates outside the 24-hour window; Instagram very likely needs App
  Review, which needs Business Verification. Meta allows business support
  bots, not general-purpose chatbots.

Waiting on Roshaan: the OpenAI key; the Shopify token; the shop's delivery,
returns and pricing rules, so drafts are right. Depends on lane 1 for WhatsApp
through Texnity and, later, on lane 2's answer bank.
