"""python -m chatwatch.worker — drains the raw-event queue and runs the clock.

One loop, one process:

* every pass: process pending webhooks (normalise, store, rebuild waits);
* every SLA_TICK_SECONDS: staff/manager alerts, the opening summary, the
  silence alarm, urgent account events (all inside one advisory lock, so a
  second worker started by mistake cannot double-send);
* every 6 hours: the retention sweep;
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

from . import instagram_api, metrics, sla, store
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
    make_sender,
)
from .config import Settings
from .db import connect, migrate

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

        # 1. Staff and manager alerts for chats waiting too long.
        rows = metrics.waiting(conn, settings, now)
        by_id = {r.conversation_id: r for r in rows}
        open_waits = [sla.OpenWait(r.conversation_id, r.channel, r.label, r.waiting_since, r.origin) for r in rows]
        history = []
        if rows:
            history = [
                sla.SentAlert(a["conversation_id"], a["kind"], a["sent_at"])
                for a in conn.execute(
                    "select conversation_id, kind, sent_at from alerts"
                    " where kind in ('staff', 'manager') and conversation_id = any(%s) and sent_at >= %s",
                    (list(by_id), min(r.waiting_since for r in rows)),
                )
            ]
        due = sla.due_alerts(open_waits, history, now, hours, th)
        for level in (STAFF, MANAGER):
            items = [d for d in due if d.level == level]
            if not items:
                continue
            limit = th.seconds_for(level)
            title = (
                f"{_plural(len(items), 'chat')} waiting over {human_duration(limit)}"
                if level == STAFF
                else f"Escalation: {_plural(len(items), 'chat')} unanswered over {human_duration(limit)}"
            )
            batch = AlertBatch(
                kind=level,
                title=title,
                items=tuple(AlertItem(d.wait.channel, d.wait.customer_label, d.business_waited, d.wait.conversation_id) for d in items),
                link=link,
            )
            n = _send(sender, batch)
            if n is not None:
                for d in items:
                    _record(conn, now, level, n, d.wait.conversation_id, d.wait.started_at)
                sent[level] = len(items)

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
                    title=f"Good morning — while closed ({format_window(window.closed_from, window.opened_at, hours.tz)})",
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
        last = conn.execute("select max(received_at) as at from raw_events").fetchone()["at"]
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
            batch = AlertBatch(kind=ACCOUNT, title="Watchdog connection problem", lines=lines, link=link)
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
            f"WhatsApp is disconnected from the API{why}: missed chats are NOT being detected. "
            "Reconnect the number through the provider."
        )
    return f"{e['channel']}: {kind}"


def heartbeat(conn: psycopg.Connection) -> None:
    conn.execute(
        "insert into worker_heartbeat (name, beat_at) values ('worker', now())"
        " on conflict (name) do update set beat_at = now()"
    )


class Worker:
    def __init__(self, settings: Settings, sender: AlertSender):
        self.settings = settings
        self.sender = sender
        self.running = True
        self.http = httpx.Client(timeout=15)
        self.next_sla = 0.0
        self.next_purge = 0.0
        self.next_ig = 0.0
        self.next_ig_poll = 0.0

    def stop(self, *_):
        log.info("stopping")
        self.running = False

    def step(self, conn: psycopg.Connection) -> int:
        processed = 0
        while processed < 200 and store.process_next(conn, self.settings):
            processed += 1
        mono = time.monotonic()
        now = store.utcnow()
        if mono >= self.next_sla:
            sla_tick(conn, self.settings, self.sender, now)
            self.next_sla = mono + self.settings.sla_tick_seconds
        if mono >= self.next_purge:
            store.purge(conn, self.settings, now)
            self.next_purge = mono + PURGE_EVERY
        if self.settings.ig_access_token and mono >= self.next_ig:
            try:
                instagram_api.refresh_token_if_due(conn, self.settings, now, self.http)
                instagram_api.lookup_usernames(conn, self.settings, self.http)
            except httpx.HTTPError as exc:
                log.warning("instagram API unreachable: %s", exc)
            self.next_ig = mono + 60
        if self.settings.ig_poll_seconds > 0 and mono >= self.next_ig_poll:
            try:
                instagram_api.poll_conversations(conn, self.settings, now, self.http)
            except httpx.HTTPError as exc:
                log.warning("instagram poll unreachable: %s", exc)
            self.next_ig_poll = mono + self.settings.ig_poll_seconds
        heartbeat(conn)
        return processed

    def run(self) -> None:
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        conn = None
        while self.running:
            try:
                if conn is None or conn.closed:
                    conn = connect(self.settings.database_url)
                if self.step(conn) == 0:
                    time.sleep(1)
            except psycopg.OperationalError as exc:
                log.error("database unavailable, retrying in 5s: %s", exc)
                conn = None
                time.sleep(5)


def main() -> None:
    settings = Settings.from_env()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its INFO line prints URLs, which carry tokens
    migrate(settings.database_url)
    sender = make_sender(settings)
    log.info("worker starting; alerts via %s; provider %s", sender.name, settings.wa_provider)
    Worker(settings, sender).run()


if __name__ == "__main__":
    main()
