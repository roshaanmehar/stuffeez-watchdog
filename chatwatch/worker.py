"""The clock: what runs every minute.

On Vercel, Vercel Cron calls /api/cron/tick once a minute, which runs
``tick()``. Locally, ``python -m chatwatch.worker`` runs the same ``tick()`` in a
loop. Each tick:

* retries any webhook whose processing failed on arrival;
* sends staff/manager alerts, the opening summary, the silence alarm and urgent
  account events (all inside one advisory lock, so two overlapping ticks
  cannot double-send);
* every 6 hours, the retention sweep;
* with an Instagram token: token upkeep, username lookups, and the optional
  Conversations API poll.
"""

from __future__ import annotations

import logging
import signal
import time
from datetime import datetime, timedelta

import httpx
import psycopg

from . import fastclock, instagram_api, metrics, shop_settings, sla, store
from .alerts import (
    ACCOUNT,
    MANAGER,
    STAFF,
    SUMMARY,
    SILENCE,
    AlertBatch,
    AlertItem,
    AlertSender,
    format_window,
    human_duration,
)
from .config import Settings, load_dotenv
from .db import connect
from .push import make_sender
from .replies import engine as replies_engine

log = logging.getLogger("chatwatch.worker")

SLA_LOCK = 4_217_002
PURGE_EVERY = 6 * 3600


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def _record(
    conn: psycopg.Connection,
    now: datetime,
    kind: str,
    recipients: int,
    conversation_id=None,
    wait_started_at=None,
    dedupe_key=None,
):
    # sent_at is the tick's own clock, not the database's: the de-duplication
    # compares it with wait start times read on that same clock, and two
    # clocks that drift apart re-send every alert.
    conn.execute(
        "insert into alerts (kind, conversation_id, wait_started_at, dedupe_key, recipients, sent_at)"
        " values (%s, %s, %s, %s, %s, %s) on conflict (dedupe_key) do nothing",
        (kind, conversation_id, wait_started_at, dedupe_key, recipients, now),
    )


def _send(sender: AlertSender, batch: AlertBatch) -> int | None:
    try:
        return sender.send(batch)
    except Exception as exc:  # noqa: BLE001 — not recorded, so the next tick retries
        log.error("alert not delivered (%s, will retry): %s", batch.kind, exc)
        return None


def sla_tick(conn: psycopg.Connection, settings: Settings, sender: AlertSender, now: datetime) -> dict[str, int]:
    """Send whatever is due. Returns counts by kind, for the log and the tests."""
    sent: dict[str, int] = {}
    link = settings.public_base_url + "/" if settings.public_base_url else ""
    hours, th = settings.hours, settings.thresholds
    with conn.transaction():
        if not conn.execute("select pg_try_advisory_xact_lock(%s) as ok", (SLA_LOCK,)).fetchone()["ok"]:
            return sent

        # 1. Staff alerts (repeating, then loud) and the manager escalation,
        # one notification per chat so tapping it opens that chat and "On it"
        # stops that one.
        rows = metrics.waiting(conn, settings, now)
        by_id = {r.conversation_id: r for r in rows}
        open_waits = [
            sla.OpenWait(r.conversation_id, r.channel, r.label, r.waiting_since, r.origin,
                         preview=r.preview if settings.notify_with_text else None)
            for r in rows
        ]
        history, acks = [], []
        if rows:
            since = min(r.waiting_since for r in rows)
            history = [
                sla.SentAlert(a["conversation_id"], a["kind"], a["sent_at"])
                for a in conn.execute(
                    "select conversation_id, kind, sent_at from alerts"
                    " where kind in ('staff', 'manager') and conversation_id = any(%s) and sent_at >= %s",
                    (list(by_id), since),
                )
            ]
            acks = [
                sla.Ack(a["conversation_id"], a["acked_at"])
                for a in conn.execute(
                    "select conversation_id, acked_at from acknowledgements where conversation_id = any(%s) and acked_at >= %s",
                    (list(by_id), since),
                )
            ]
        for d in sla.due_alerts(open_waits, history, now, hours, th, acks):
            waited = human_duration(d.business_waited)
            if d.level == MANAGER:
                title = f"Escalation: {d.wait.customer_label} unanswered {waited}"
            elif d.repeat:
                title = f"Still waiting {waited}: {d.wait.customer_label}"
            else:
                title = f"Waiting {waited}: {d.wait.customer_label}"
            batch = AlertBatch(
                kind=d.level,
                title=title,
                items=(AlertItem(d.wait.channel, d.wait.customer_label, d.business_waited, d.wait.conversation_id),),
                link=link,
                loud=d.loud,
                preview=d.wait.preview,
            )
            n = _send(sender, batch)
            if n is not None:
                _record(conn, now, d.level, n, d.wait.conversation_id, d.wait.started_at)
                sent[d.level] = sent.get(d.level, 0) + 1

        # 2. The opening summary: what came in while the shop was closed.
        keys = [r["dedupe_key"] for r in conn.execute(
            "select dedupe_key from alerts where kind = 'summary' and sent_at > %s", (now - timedelta(days=2),)
        )]
        window = sla.summary_due(now, hours, keys)
        if window is not None:
            start = window.closed_from or (window.opened_at - timedelta(hours=12))
            counts = conn.execute(
                "select count(*) as came_in,"
                " count(*) filter (where answered_at is not null and answered_at < %(opened)s) as answered_while_closed,"
                " count(*) filter (where channel = 'whatsapp') as whatsapp,"
                " count(*) filter (where channel = 'instagram') as instagram"
                " from waits where origin = 'live' and started_at >= %(start)s and started_at < %(opened)s",
                {"start": start, "opened": window.opened_at},
            ).fetchone()
            still = [r for r in rows if r.origin == "live" and start <= r.waiting_since < window.opened_at]
            if counts["came_in"] or still:
                batch = AlertBatch(
                    kind=SUMMARY,
                    title=f"While closed, {format_window(window.closed_from, window.opened_at, hours.tz)}",
                    lines=(
                        f"{_plural(counts['came_in'], 'chat')} came in "
                        f"(WhatsApp {counts['whatsapp']}, Instagram {counts['instagram']}); "
                        f"{counts['answered_while_closed']} already answered.",
                        f"Still waiting: {len(still)}" + (":" if still else "."),
                    ),
                    items=tuple(AlertItem(r.channel, r.label, r.wall_waited, r.conversation_id) for r in still[:15]),
                    link=link,
                )
                n = _send(sender, batch)
                if n is not None:
                    _record(conn, now, SUMMARY, n, dedupe_key=window.key)
                    sent[SUMMARY] = 1
            else:
                _record(conn, now, SUMMARY, 0, dedupe_key=window.key)  # nothing to say; do not ask again

        # 3. Silence: open, and no webhook from either inbox for hours.
        # Captured Texnity events are not read yet, so they do not prove chats are being watched.
        last = conn.execute("select max(received_at) as at from raw_events where status <> 'captured'").fetchone()["at"]
        skeys = [r["dedupe_key"] for r in conn.execute(
            "select dedupe_key from alerts where kind = 'silence' and sent_at > %s", (now - timedelta(days=7),)
        )]
        key = sla.silence_due(now, hours, last, settings.silence_alert_hours, skeys)
        if key is not None:
            batch = AlertBatch(
                kind=SILENCE,
                title=f"No messages received for {human_duration(int((now - last).total_seconds()))}",
                lines=(
                    "The shop is open but neither WhatsApp nor Instagram has sent anything.",
                    "If the WhatsApp Business app shows Disconnected under Settings > Account > Business Platform, "
                    "reconnect it; otherwise check the dashboard's health line.",
                ),
                link=link,
            )
            n = _send(sender, batch)
            if n is not None:
                _record(conn, now, SILENCE, n, dedupe_key=key)
                sent[SILENCE] = 1

        # 4. Urgent lifecycle events, once each.
        events = conn.execute(
            "select e.id, e.channel, e.kind, e.detail from account_events e"
            " where e.urgent and e.received_at > %s"
            " and not exists (select 1 from alerts a where a.dedupe_key = 'account:' || e.id)"
            " order by e.id",
            (now - timedelta(days=7),),
        ).fetchall()
        if events:
            lines = tuple(_account_line(e) for e in events)
            batch = AlertBatch(kind=ACCOUNT, title="WhatsApp connection problem", lines=lines, link=link)
            n = _send(sender, batch)
            if n is not None:
                for e in events:
                    _record(conn, now, ACCOUNT, n, dedupe_key=f"account:{e['id']}")
                sent[ACCOUNT] = len(events)
    if sent:
        log.info("alerts sent: %s", sent)
    return sent


def _account_line(e) -> str:
    kind, detail = e["kind"], e["detail"] or {}
    reason = (detail.get("disconnection_info") or {}).get("reason")
    if kind == "HISTORY_DECLINED":
        return "WhatsApp history sharing was turned off, so the response-time baseline will be empty."
    if "REMOVED" in kind or "OFFBOARD" in kind or "UNINSTALLED" in kind:
        why = f" ({reason})" if reason else ""
        return (
            f"WhatsApp is disconnected{why}. Missed chats are not being detected. "
            "Reconnect the number in YCloud."
        )
    return f"{e['channel']}: {kind}"


def heartbeat(conn: psycopg.Connection) -> None:
    conn.execute(
        "insert into worker_heartbeat (name, beat_at) values ('tick', now())"
        " on conflict (name) do update set beat_at = now()"
    )


def _due(conn: psycopg.Connection, key: str, every: timedelta, now: datetime) -> bool:
    """True (and remembered) when ``every`` has passed since the last time."""
    last = store.kv_get(conn, key)
    if last and now - datetime.fromisoformat(last) < every:
        return False
    store.kv_set(conn, key, now.isoformat())
    return True


def tick(
    conn: psycopg.Connection,
    settings: Settings,
    now: datetime | None = None,
    sender: AlertSender | None = None,
    http: httpx.Client | None = None,
    budget_seconds: float = 20.0,
) -> dict:
    """One minute's work. Returns what it did, for the cron response and the log."""
    now = now or store.utcnow()
    started = time.monotonic()
    # A manager's changes in the app (shop_settings) override the environment.
    settings = shop_settings.effective(conn, settings)
    retried = 0
    while time.monotonic() - started < budget_seconds and store.process_next(conn, settings):
        retried += 1
    sent = sla_tick(conn, settings, sender or make_sender(settings, conn), now)
    fastclock.nudge(conn, settings, now, only_earlier=False)  # when the database's 10-second clock should call next
    purged = store.purge(conn, settings, now) if _due(conn, "last_purge_at", timedelta(hours=6), now) else {}
    if settings.ig_access_token and http is not None:
        try:
            instagram_api.refresh_token_if_due(conn, settings, now, http)
            instagram_api.lookup_usernames(conn, settings, http)
            if settings.ig_poll_seconds > 0 and _due(conn, "last_ig_poll_at", timedelta(seconds=settings.ig_poll_seconds), now):
                instagram_api.poll_conversations(conn, settings, now, http)
        except httpx.HTTPError as exc:
            log.warning("instagram API unreachable: %s", exc)
    replied = replies_engine.tick_safely(conn, settings, http)  # AI replies the database's reply clock missed
    heartbeat(conn)
    return {"retried": retried, "alerts": sent, "purged": {k: v for k, v in purged.items() if v}, "replies": replied}


def main() -> None:
    """Local development: run tick() every SLA_TICK_SECONDS against DATABASE_URL."""
    load_dotenv()
    settings = Settings.from_env()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its INFO line prints URLs, which carry tokens
    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    http = httpx.Client(timeout=15)
    conn = None
    log.info("local worker: a tick every %ss", settings.sla_tick_seconds)
    while running:
        try:
            if conn is None or conn.closed:
                conn = connect(settings.database_url)
            result = tick(conn, settings, http=http)
            if result["retried"] or result["alerts"]:
                log.info("tick: %s", result)
        except psycopg.OperationalError as exc:
            log.error("database unavailable, retrying: %s", exc)
            conn = None
        time.sleep(settings.sla_tick_seconds)


if __name__ == "__main__":
    main()
