# Stuffeez chat watchdog

Watches the shop's WhatsApp and Instagram inboxes and alerts staff, then the
manager, when a customer is left waiting. Live at watch.stuffeez.pk: one
FastAPI function on Vercel (`api/index.py`, cron every minute to
`/api/cron/tick`), Supabase Postgres (`migrations/`), Web Push to a staff web
app (`chatwatch/static/`), sign-in through serp's Clerk. `README.md` has the
setup and every setting; `.env.example` lists every variable by name.

## Working with Roshaan

- **Discuss before building.** Findings, a plan and his questions first; build
  only after he agrees. Details in a pasted brief are not his decisions until
  he says so.
- **The UI matches serp exactly**: fonts, Solar icons, colour tokens, logo.
  Read them from `R:/Code/EXTRA/serp` by absolute path; never `cd` into it.
- **Customer data is personal data**: store only what is needed, keep it on
  our server, never log message bodies, keep retention configurable.
- **Secrets** live in Vercel and the git-ignored `.env`; never print or paste
  one. Tests never read `.env` (`tests/conftest.py`).
- **Commits and shell:** the `house-rules` skill, sections 1, 2 and 8.
- **Shipping:** merge into `phase-1-watchdog`; pushing it and fast-forwarding
  `main` deploys to Vercel, and pushing is Roshaan's call each time.

## Lanes

Stages 1 to 3 are built in parallel worktrees. Read `docs/LANES.md` before
starting in any of them: it has each lane's folder, branch, database,
migration numbers, scope, open questions and the rules that keep the lanes
from colliding.

## Tests

`docker compose up -d db` (from this folder only), then
`.venv/Scripts/python -m pytest -q`. A lane's `.env.test` points the suite at
that lane's own database.
