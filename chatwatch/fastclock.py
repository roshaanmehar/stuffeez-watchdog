"""The 10-second alert clock, without calling the app every 10 seconds.

Vercel's cron runs the whole tick once a minute, so a 2-minute alert used to
land between 2 and 3 minutes. Calling Vercel every few seconds instead would
cost money for nothing, because almost every call would find nothing due.

So the app writes down when the next alert is due (``alert_clock.due_at``,
migration 012) and the database watches that time: Supabase's pg_cron runs a
one-row check every 10 seconds, and only when an alert is due does pg_net ask
the app to send (``POST /api/cron/alerts``, which runs the alerts and nothing
else). Running cost: 8,640 one-row reads a day inside the database, which is
free, and one call to Vercel per alert actually due.

``due_at`` is written:

* after every send, by the alert clock itself (the next repeat, the loud
  repeat, the escalation, the next chat);
* when a message changes who is waiting (store.apply_batch), only ever
  earlier, so a new wait's first alert is never later than the clock says.

When it is late (On it, a reply, a settings change), the database asks once,
the app finds nothing to send and writes the right time. When the database
clock is not set up, or misses, Vercel's minute tick still sends everything,
so this only ever makes alerts sooner.

The rules are sla.due_alerts'; ``next_due`` asks the same questions about the
future, and the suite checks the two agree.
"""

# No "from __future__ import annotations": FastAPI must see the route's
# signature, and it is defined inside register().
import logging
import secrets
from datetime import datetime, timedelta
from typing import Annotated, Iterable

import psycopg
from fastapi import Header, HTTPException

from . import metrics, sla, store
from .business_hours import BusinessHours

log = logging.getLogger("chatwatch.fastclock")

HORIZON = timedelta(days=14)


def when_open_for(hours: BusinessHours, start: datetime, seconds: int) -> datetime | None:
    """The first moment at which ``seconds`` of opening time have passed since
    ``start``: the inverse of BusinessHours.business_seconds. Always a moment
    the shop is open (sla.due_alerts sends nothing while it is closed)."""
    remaining = timedelta(seconds=max(0, seconds))
    for s, e in hours.intervals(start, start + HORIZON):
        if remaining < e - s:
            return s + remaining
        remaining -= e - s
    return None


def next_due(
    open_waits: Iterable[sla.OpenWait],
    sent: Iterable[sla.SentAlert],
    now: datetime,
    hours: BusinessHours,
    thresholds: sla.Thresholds,
    acks: Iterable[sla.Ack] = (),
    after: datetime | None = None,
) -> datetime | None:
    """When sla.due_alerts will next return something, or None. A moment in
    the past means something is due already. ``after``: only moments later
    than this (right after a send, anything still due is a send that failed,
    which the minute tick retries; asking every few seconds would not help)."""
    sent, acks = list(sent), list(acks)
    times: list[datetime] = []
    for w in open_waits:
        if w.origin != "live" or sla.acknowledged(w, acks):
            continue
        stale_at = w.started_at + thresholds.stale_after
        staff_sent = [s.sent_at for s in sent if s.conversation_id == w.conversation_id
                      and s.level == sla.STAFF and s.sent_at >= w.started_at]
        candidates = []
        if not staff_sent:
            candidates.append(when_open_for(hours, w.started_at, thresholds.staff_seconds))
        elif thresholds.repeat_every_seconds:
            again = max(staff_sent) + timedelta(seconds=thresholds.repeat_every_seconds)
            candidates.append(hours.next_opening(again))
        if not sla.already_alerted(w, sla.MANAGER, sent):
            candidates.append(when_open_for(hours, w.started_at, thresholds.manager_seconds))
        times += [t for t in candidates if t is not None and t <= stale_at and (after is None or t > after)]
    return min(times) if times else None


def _gather(conn: psycopg.Connection, settings, now: datetime):
    """The open waits, the alerts already sent and the On its, read the way
    worker.sla_tick reads them."""
    rows = metrics.waiting(conn, settings, now)
    waits = [sla.OpenWait(r.conversation_id, r.channel, r.label, r.waiting_since, r.origin) for r in rows]
    if not waits:
        return waits, [], []
    ids, since = [w.conversation_id for w in waits], min(w.started_at for w in waits)
    sent = [sla.SentAlert(a["conversation_id"], a["kind"], a["sent_at"]) for a in conn.execute(
        "select conversation_id, kind, sent_at from alerts"
        " where kind in ('staff', 'manager') and conversation_id = any(%s) and sent_at >= %s", (ids, since))]
    acks = [sla.Ack(a["conversation_id"], a["acked_at"]) for a in conn.execute(
        "select conversation_id, acked_at from acknowledgements where conversation_id = any(%s) and acked_at >= %s",
        (ids, since))]
    return waits, sent, acks


def refresh(conn: psycopg.Connection, settings, now: datetime | None = None, only_earlier: bool = False) -> datetime | None:
    """Work out when the next alert is due and write it down. ``only_earlier``
    (after a message arrives) never moves the time later, so two writers
    cannot push a due alert back. Otherwise this runs right after a send, so
    only times still to come count."""
    now = now or store.utcnow()
    waits, sent, acks = _gather(conn, settings, now)
    due = next_due(waits, sent, now, settings.hours, settings.thresholds, acks, after=None if only_earlier else now)
    if only_earlier:
        if due is not None:
            conn.execute(
                "update alert_clock set due_at = least(coalesce(due_at, %s), %s), updated_at = now() where id", (due, due)
            )
    else:
        conn.execute("update alert_clock set due_at = %s, updated_at = now() where id", (due,))
    return due


def nudge(conn: psycopg.Connection, settings, now: datetime | None = None, only_earlier: bool = True) -> None:
    """refresh() that never lets a failure here stop what called it (a message
    being stored, the minute tick): the minute tick still sends everything."""
    try:
        with conn.transaction():
            refresh(conn, settings, now, only_earlier=only_earlier)
    except Exception as exc:  # noqa: BLE001
        log.error("could not update the alert clock: %s", type(exc).__name__)


def status(conn: psycopg.Connection) -> dict:
    row = conn.execute("select due_at, poked_at from alert_clock where id").fetchone()
    return {"due_at": row["due_at"] if row else None, "poked_at": row["poked_at"] if row else None,
            "last_run_at": store.kv_get(conn, LAST_RUN_KEY)}


LAST_RUN_KEY = "alert_clock_last_run_at"


def register(app, db, settings_fn) -> None:
    """``POST /api/cron/alerts``: what the database calls when an alert is due."""
    from . import shop_settings
    from .push import make_sender
    from .worker import sla_tick

    @app.post("/api/cron/alerts")
    def cron_alerts(authorization: Annotated[str | None, Header()] = None):
        secret = settings_fn().alerts_poke_secret
        if not secret or not secrets.compare_digest((authorization or "").encode(), f"Bearer {secret}".encode()):
            raise HTTPException(401, "not the alert clock")
        now = store.utcnow()
        with db() as conn:
            settings = shop_settings.effective(conn, settings_fn())
            sent = sla_tick(conn, settings, make_sender(settings, conn), now)
            due = refresh(conn, settings, now)
            store.kv_set(conn, LAST_RUN_KEY, now.isoformat())
        log.info("alert clock: sent %s, next due %s", sent, due)
        return {"alerts": sent, "next_due": due}
