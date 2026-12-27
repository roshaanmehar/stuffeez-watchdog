"""Everything that writes to the database: the raw-event queue, messages,
conversations and their derived waits, contacts, account events, retention.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from . import fastclock, ig_dedupe
from .business_hours import BusinessHours
from .config import Settings
from .models import INSTAGRAM, WHATSAPP, NormalisedBatch, NormalisedMessage
from .normalise import instagram, whatsapp_meta, whatsapp_texnity, whatsapp_ycloud
from .waits import DISMISSED, OUTBOUND, TimelineMessage, derive_waits

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 8


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# -- the queue ----------------------------------------------------------------


def insert_raw_event(conn: psycopg.Connection, channel: str, provider: str, body: Any) -> int:
    row = conn.execute(
        "insert into raw_events (channel, provider, body) values (%s, %s, %s) returning id",
        (channel, provider, Jsonb(body)),
    ).fetchone()
    return row["id"]


def quarantine_raw_event(
    conn: psycopg.Connection, channel: str, provider: str, body_text: str, signature_headers: dict[str, str]
) -> int:
    """Keep a webhook whose signature did not verify, unprocessed (migration 003)."""
    row = conn.execute(
        "insert into raw_events (channel, provider, body, status, body_text, signature_headers, last_error)"
        " values (%s, %s, null, 'quarantined', %s, %s, 'signature did not verify') returning id",
        (channel, provider, body_text, Jsonb(signature_headers)),
    ).fetchone()
    return row["id"]


def normalise(channel: str, provider: str, body: Any, settings: Settings) -> NormalisedBatch:
    """Dispatch a stored body to its normaliser. A list body is a batch of events."""
    if isinstance(body, list):
        batch = NormalisedBatch()
        for item in body:
            batch.extend(normalise(channel, provider, item, settings))
        return batch
    if not isinstance(body, dict):
        return NormalisedBatch(ignored=1)
    if channel == INSTAGRAM:
        return instagram.normalise(body)
    if provider == "texnity":
        return whatsapp_texnity.normalise(body, settings.wa_business_numbers)
    if provider == "ycloud":
        return whatsapp_ycloud.normalise(body, settings.wa_business_numbers)
    return whatsapp_meta.normalise(body, settings.wa_business_numbers)


def process_next(conn: psycopg.Connection, settings: Settings, event_id: int | None = None) -> bool:
    """Claim one pending raw event (the oldest due, or ``event_id``) and apply it.
    False when there is nothing to claim."""
    with conn.transaction():
        if event_id is None:
            row = conn.execute(
                "select id, channel, provider, body, attempts from raw_events"
                " where status = 'pending' and available_at <= now()"
                " order by available_at, id limit 1 for update skip locked"
            ).fetchone()
        else:
            row = conn.execute(
                "select id, channel, provider, body, attempts from raw_events"
                " where id = %s and status = 'pending' for update skip locked",
                (event_id,),
            ).fetchone()
        if row is None:
            return False
        try:
            with conn.transaction():  # a savepoint: a failure leaves the claim intact
                batch = normalise(row["channel"], row["provider"], row["body"], settings)
                affected = apply_batch(conn, batch, row["id"], settings)
            summary = {
                "messages": len(batch.messages),
                "contacts": len(batch.contacts),
                "account_events": len(batch.account_events),
                "ignored": batch.ignored,
                "conversations": len(affected),
            }
            conn.execute(
                "update raw_events set status = 'done', processed_at = now(), attempts = attempts + 1,"
                " last_error = null, summary = %s where id = %s",
                (Jsonb(summary), row["id"]),
            )
            log.info("raw event %s processed: %s", row["id"], summary)
        except Exception as exc:  # noqa: BLE001 — any failure is recorded and retried
            attempts = row["attempts"] + 1
            status = "failed" if attempts >= MAX_ATTEMPTS else "pending"
            delay = min(5 * 2**attempts, 3600)
            # The exception's class and message only: never the body.
            error = f"{type(exc).__name__}: {str(exc)[:300]}"
            conn.execute(
                "update raw_events set status = %s, attempts = %s, last_error = %s,"
                " available_at = now() + make_interval(secs => %s) where id = %s",
                (status, attempts, error, delay, row["id"]),
            )
            log.error("raw event %s failed (attempt %s, %s): %s", row["id"], attempts, status, error)
    return True


# -- applying a batch ---------------------------------------------------------


def resolve_customer(conn: psycopg.Connection, m: NormalisedMessage) -> str:
    """The key this customer's conversation uses, whichever of their ids this payload carried."""
    if m.channel != WHATSAPP:
        return m.customer_id
    aliases = []
    if m.customer_phone:
        aliases.append(m.customer_phone)
    if m.customer_user_id:
        aliases.append("u:" + m.customer_user_id)
    if not aliases:
        return m.customer_id
    found = {
        r["alias"]: r["customer_id"]
        for r in conn.execute(
            "select alias, customer_id from identity_links where channel = %s and alias = any(%s)",
            (m.channel, aliases),
        )
    }
    # The phone's mapping wins when two earlier conversations disagree.
    canonical = next((found[a] for a in aliases if a in found), m.customer_id)
    for alias in aliases:
        if alias not in found:
            conn.execute(
                "insert into identity_links (channel, alias, customer_id) values (%s, %s, %s)"
                " on conflict do nothing",
                (m.channel, alias, canonical),
            )
    return canonical


def upsert_conversation(conn: psycopg.Connection, m: NormalisedMessage, customer_id: str) -> int:
    row = conn.execute(
        "insert into conversations (channel, business_id, customer_id, customer_name, customer_phone)"
        " values (%s, %s, %s, %s, %s)"
        " on conflict (channel, business_id, customer_id) do update set"
        "   customer_name = coalesce(excluded.customer_name, conversations.customer_name),"
        "   customer_phone = coalesce(excluded.customer_phone, conversations.customer_phone),"
        "   updated_at = now()"
        " returning id",
        (m.channel, m.business_id, customer_id, m.customer_name, m.customer_phone),
    ).fetchone()
    return row["id"]


def apply_batch(conn: psycopg.Connection, batch: NormalisedBatch, raw_event_id: int | None, settings: Settings) -> set[int]:
    affected: set[int] = set()
    for m in batch.messages:
        customer_id = resolve_customer(conn, m)
        conv_id = upsert_conversation(conn, m, customer_id)
        text = m.text if settings.store_message_text else None
        settled = ig_dedupe.settle(conn, conv_id, m, text, raw_event_id)  # Instagram's poll copies
        if settled is not None:
            if settled == ig_dedupe.MERGED:
                affected.add(conv_id)
            continue
        row = conn.execute(
            "insert into messages (conversation_id, channel, external_id, direction, sent_at, msg_type, text,"
            " media_id, media_mime, media_url, reply_to_id, sent_via, origin, raw_event_id)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
            " on conflict (channel, external_id) do update set"
            # A history media follow-up re-sends a placeholder's wamid with the media.
            "   media_id = coalesce(messages.media_id, excluded.media_id),"
            "   media_mime = coalesce(messages.media_mime, excluded.media_mime),"
            "   media_url = coalesce(messages.media_url, excluded.media_url),"
            "   text = coalesce(messages.text, excluded.text)"
            " returning (xmax = 0) as inserted",
            (
                conv_id,
                m.channel,
                m.external_id,
                m.direction,
                m.sent_at,
                m.msg_type,
                text,
                m.media_id,
                m.media_mime,
                m.media_url,
                m.reply_to_id,
                "app" if m.direction == OUTBOUND else None,
                m.origin,
                raw_event_id,
            ),
        ).fetchone()
        if row["inserted"]:
            affected.add(conv_id)

    for c in batch.contacts:
        conn.execute(
            "insert into contacts (channel, customer_id, display_name, phone, source) values (%s, %s, %s, %s, %s)"
            " on conflict (channel, customer_id) do update set display_name = excluded.display_name,"
            " phone = coalesce(excluded.phone, contacts.phone), source = excluded.source, updated_at = now()",
            (c.channel, c.customer_id, c.display_name, c.phone, c.source),
        )

    for e in batch.account_events:
        conn.execute(
            "insert into account_events (channel, business_id, kind, urgent, detail, occurred_at, raw_event_id)"
            " values (%s, %s, %s, %s, %s, %s, %s)",
            (e.channel, e.business_id, e.kind, e.urgent, Jsonb(e.detail), e.occurred_at, raw_event_id),
        )

    for conv_id in sorted(affected):
        recompute(conn, conv_id, settings.hours)
    if affected:
        fastclock.nudge(conn, settings)  # a new wait's first alert, for the 10-second clock
        _reply_clock(conn, affected)  # the AI's reply after the customer stops typing (replies/engine.py)
    return affected


def _reply_clock(conn: psycopg.Connection, affected: set[int]) -> None:
    from .replies import engine  # imports this module

    engine.nudge(conn, affected)


def recompute(conn: psycopg.Connection, conversation_id: int, hours: BusinessHours) -> None:
    """Rebuild a conversation's waits from its whole timeline, and its cached state."""
    conn.execute("select id from conversations where id = %s for update", (conversation_id,))
    rows = conn.execute(
        "select external_id, direction, sent_at, msg_type, origin from messages where conversation_id = %s",
        (conversation_id,),
    ).fetchall()
    timeline = [TimelineMessage(r["external_id"], r["direction"], r["sent_at"], r["msg_type"], r["origin"]) for r in rows]
    waits = derive_waits(timeline)
    channel = conn.execute("select channel from conversations where id = %s", (conversation_id,)).fetchone()["channel"]

    conn.execute("delete from waits where conversation_id = %s", (conversation_id,))
    if waits:
        with conn.cursor() as cur:
            cur.executemany(
                "insert into waits (conversation_id, channel, started_at, first_message_id, origin, inbound_count,"
                " answered_at, answer_message_id, answer_type, response_seconds, business_response_seconds, out_of_hours)"
                " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [
                    (
                        conversation_id,
                        channel,
                        w.started_at,
                        w.first_message_id,
                        w.origin,
                        w.inbound_count,
                        w.answered_at,
                        w.answer_message_id,
                        w.answer_type,
                        w.response_seconds,
                        hours.business_seconds(w.started_at, w.answered_at) if w.answered_at else None,
                        not hours.is_open(w.started_at),
                    )
                    for w in waits
                ],
            )

    last = waits[-1] if waits else None
    state = "waiting" if last and last.is_open else ("answered" if waits else "idle")
    inbound = [m.sent_at for m in timeline if m.direction == "in"]
    outbound = [m.sent_at for m in timeline if m.direction == "out" and m.msg_type != DISMISSED]
    conn.execute(
        "update conversations set state = %s, waiting_since = %s, waiting_origin = %s,"
        " last_inbound_at = %s, last_outbound_at = %s, last_message_at = %s, updated_at = now() where id = %s",
        (
            state,
            last.started_at if state == "waiting" else None,
            last.origin if state == "waiting" else None,
            max(inbound) if inbound else None,
            max(outbound) if outbound else None,
            max(m.sent_at for m in timeline) if timeline else None,
            conversation_id,
        ),
    )


def recompute_all(conn: psycopg.Connection, hours: BusinessHours) -> int:
    """After changing BUSINESS_HOURS: rebuild every conversation's waits."""
    ids = [r["id"] for r in conn.execute("select id from conversations order by id")]
    for conv_id in ids:
        with conn.transaction():
            recompute(conn, conv_id, hours)
    return len(ids)


def dismiss(conn: psycopg.Connection, conversation_id: int, hours: BusinessHours, now: datetime | None = None) -> bool:
    """Close a waiting conversation from the dashboard ("handled elsewhere")."""
    now = now or utcnow()
    with conn.transaction():
        row = conn.execute(
            "select channel, state from conversations where id = %s for update", (conversation_id,)
        ).fetchone()
        if row is None or row["state"] != "waiting":
            return False
        # The dismissal must sort after the question it closes, even when the
        # provider's timestamps run ahead of this server's clock.
        latest = conn.execute(
            "select max(sent_at) as at from messages where conversation_id = %s", (conversation_id,)
        ).fetchone()["at"]
        if latest is not None and latest >= now:
            now = latest + timedelta(seconds=1)
        conn.execute(
            "insert into messages (conversation_id, channel, external_id, direction, sent_at, msg_type, origin)"
            " values (%s, %s, %s, 'out', %s, %s, 'live')",
            (conversation_id, row["channel"], f"{DISMISSED}:{conversation_id}:{now.isoformat()}", now, DISMISSED),
        )
        recompute(conn, conversation_id, hours)
    return True


# -- small persistent values --------------------------------------------------


def kv_get(conn: psycopg.Connection, key: str) -> str | None:
    row = conn.execute("select value from kv where key = %s", (key,)).fetchone()
    return row["value"] if row else None


def kv_set(conn: psycopg.Connection, key: str, value: str) -> None:
    conn.execute(
        "insert into kv (key, value) values (%s, %s)"
        " on conflict (key) do update set value = excluded.value, updated_at = now()",
        (key, value),
    )


# -- retention ----------------------------------------------------------------


def purge(conn: psycopg.Connection, settings: Settings, now: datetime | None = None) -> dict[str, int]:
    """Apply the retention settings. Each statement is its own transaction."""
    now = now or utcnow()
    raw_cut = now - timedelta(days=settings.raw_event_retention_days)
    text_cut = now - timedelta(days=settings.message_text_retention_days)
    msg_cut = now - timedelta(days=settings.message_retention_days)
    done: dict[str, int] = {}
    statements = {
        "raw_events": ("delete from raw_events where received_at < %s and status <> 'pending'", (raw_cut,)),
        "message_text": ("update messages set text = null where sent_at < %s and text is not null", (text_cut,)),
        "messages": ("delete from messages where sent_at < %s", (msg_cut,)),
        "waits": ("delete from waits where started_at < %s and answered_at is not null", (msg_cut,)),
        "conversations": (
            "delete from conversations c where coalesce(c.last_message_at, c.created_at) < %s"
            " and not exists (select 1 from messages m where m.conversation_id = c.id)",
            (msg_cut,),
        ),
        "account_events": ("delete from account_events where received_at < %s", (msg_cut,)),
        "alerts": ("delete from alerts where sent_at < %s", (msg_cut,)),
        "alert_deliveries": ("delete from alert_deliveries where sent_at < %s", (msg_cut,)),
        "alert_receipts": ("delete from alert_receipts where received_at < %s", (msg_cut,)),
    }
    # 0 days keeps forever (Roshaan, 2026-12-27: every message is kept for analysis).
    forever = set()
    if settings.message_text_retention_days <= 0:
        forever.add("message_text")
    if settings.message_retention_days <= 0:
        forever.update(("messages", "waits", "conversations", "account_events", "alerts", "alert_deliveries",
                        "alert_receipts"))
    if settings.raw_event_retention_days <= 0:
        forever.add("raw_events")
    for name, (sql, params) in statements.items():
        done[name] = 0 if name in forever else conn.execute(sql, params).rowcount
    if any(done.values()):
        log.info("retention sweep: %s", json.dumps(done))
    return done
