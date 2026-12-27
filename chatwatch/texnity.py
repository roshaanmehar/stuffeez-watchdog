"""Texnity's webhooks: the shop number's WhatsApp, as it happens.

Texnity, the shop number's WhatsApp coexistence partner, sends
message.received, message.sent, message.status_updated, message.failed and
chat.opened to a URL. Every request is kept (migration 010): the exact bytes,
the parsed body when it is JSON, every header name, and the values of headers
that look like a signature, a timestamp or an event id. Since 2026-12-27 the
four message events, whose shape was measured on the live endpoint, are
processed at once like any other webhook (normalise/whatsapp_texnity.py), so
WhatsApp chats wait and alert like Instagram ones. Any other event stays
'captured', unprocessed, until somebody has looked at it. Texnity sends its
webhooks unsigned; the secret in the URL is what keeps strangers out.

The URL carries its own secret, because a URL is the one thing every webhook
sender lets you set:

    https://watch.stuffeez.pk/webhooks/texnity/<TEXNITY_WEBHOOK_TOKEN>

Managers see what has come in at /api/texnity: counts per event, header names,
and each event's shape with every value blanked out. That is what the
normaliser will be written from, so no message ever has to leave the server.

Registered on the app in chatwatch/web.py.
"""

# No "from __future__ import annotations": FastAPI must see the Depends() in
# each route's signature, and ``manager`` is local to register().
import json
import logging
import re
import secrets
from typing import Annotated, Any

import psycopg
from fastapi import Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse
from psycopg.types.json import Jsonb

from .normalise import whatsapp_texnity

log = logging.getLogger("chatwatch.texnity")

PROVIDER = "texnity"
MAX_BYTES = 512 * 1024  # a message event is a few kilobytes; media arrives as a link
MIN_TOKEN = 24  # shorter than this and the URL is guessable: the endpoint stays off

# Header values worth keeping to learn how Texnity signs: anything named like a
# signature, timestamp or event id. Never a credential or Vercel's own headers.
KEEP_VALUE = ("signature", "hmac", "timestamp", "event", "webhook", "delivery", "texnity",
              "request-id", "idempotency", "user-agent", "content-type")
NEVER_VALUE = ("authorization", "cookie", "x-vercel", "forwarded", "x-real-ip")

# Where a sender usually names its event, most specific first.
EVENT_KEYS = ("event", "event_type", "eventType", "event_name", "topic", "type", "action")
EVENT_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_.:\-]{0,63}$")
PLAIN_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\-]{0,47}$")


def token_ready(token: str) -> bool:
    return len(token) >= MIN_TOKEN


def event_name(payload: Any) -> str | None:
    """The event's name, if the body says it in a usual place. Only a short
    word-like string is taken, so a message's text can never end up here."""
    if isinstance(payload, list) and payload:
        payload = payload[0]
    if not isinstance(payload, dict):
        return None
    for key in EVENT_KEYS:
        value = payload.get(key)
        if isinstance(value, dict):
            value = value.get("type") or value.get("name")
        if isinstance(value, str) and EVENT_NAME.match(value):
            return value
    return None


def kept_headers(headers) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, value in headers.items():
        n = name.lower()
        if any(b in n for b in NEVER_VALUE):
            continue
        if any(k in n for k in KEEP_VALUE):
            out[n] = value[:500]
    out["header_names"] = ",".join(sorted({h.lower() for h in headers.keys()}))
    return out


def shape(value: Any, depth: int = 0) -> Any:
    """The body's structure with every value replaced by its type. Keys that
    look like data (a phone number used as a key) are blanked too."""
    if depth > 8:
        return "..."
    if isinstance(value, dict):
        return {(k if PLAIN_KEY.match(k) else "<key>"): shape(v, depth + 1) for k, v in list(value.items())[:60]}
    if isinstance(value, list):
        return [shape(value[0], depth + 1)] if value else []
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if value is None:
        return "null"
    return "string"


def capture(conn: psycopg.Connection, body: bytes, headers) -> tuple[int, str | None, str]:
    """Store one request as a raw event. A message event whose shape is known
    (normalise/whatsapp_texnity.py) is stored 'pending', for processing like
    any other webhook; anything else stays 'captured', unprocessed, so a new
    event Texnity starts sending can be looked at before it is read. Returns
    the id, the event name and the status."""
    text = body.decode("utf-8", "replace").replace("\x00", "�")  # Postgres text cannot hold NUL
    try:
        payload = json.loads(body)
    except ValueError:
        payload = None
    if "\\u0000" in text:
        payload = None  # jsonb refuses NUL too; the bytes are still in body_text
    name = event_name(payload)
    status = "pending" if isinstance(payload, dict) and name in whatsapp_texnity.EVENTS else "captured"
    row = conn.execute(
        "insert into raw_events (channel, provider, body, status, body_text, signature_headers, event_name)"
        " values ('whatsapp', %s, %s, %s, %s, %s, %s) returning id",
        (PROVIDER, None if payload is None else Jsonb(payload), status, text, Jsonb(kept_headers(headers)), name),
    ).fetchone()
    return row["id"], name, status


def summary(conn: psycopg.Connection, token: str) -> dict[str, Any]:
    """What managers see: no message text, no number, no value from a body."""
    by_event = conn.execute(
        "select event_name as event, count(*) as n, max(received_at) as last_at from raw_events"
        " where provider = %s group by event_name order by max(received_at) desc",
        (PROVIDER,),
    ).fetchall()
    recent = conn.execute(
        "select distinct on (coalesce(event_name, '')) event_name, body from raw_events"
        " where provider = %s order by coalesce(event_name, ''), received_at desc limit 20",
        (PROVIDER,),
    ).fetchall()
    headers = conn.execute(
        "select signature_headers from raw_events where provider = %s"
        " order by received_at desc limit 100",
        (PROVIDER,),
    ).fetchall()
    names: set[str] = set()
    signature: set[str] = set()
    for r in headers:
        h = r["signature_headers"] or {}
        names.update(n for n in (h.get("header_names") or "").split(",") if n)
        signature.update(k for k in h if k != "header_names")
    return {
        "ready": token_ready(token),
        "min_token": MIN_TOKEN,
        "events": sum(r["n"] for r in by_event),
        "last_at": max((r["last_at"] for r in by_event), default=None),
        "by_event": [dict(r) for r in by_event],
        "header_names": sorted(names),
        "signature_headers": sorted(signature),
        "shapes": {(r["event_name"] or "(no event name)"): shape(r["body"]) for r in recent if r["body"] is not None},
    }


def register(app, db, settings_fn, manager) -> None:
    """Add the capture endpoint and the managers' view to ``app``."""

    def check(token: str) -> None:
        expected = settings_fn().texnity_webhook_token
        if not token_ready(expected):
            raise HTTPException(404, "Not Found")  # not set up: as if the route did not exist
        if not secrets.compare_digest(token.encode(), expected.encode()):
            log.warning("texnity webhook refused: wrong token")
            raise HTTPException(401, "wrong token")

    @app.get("/webhooks/texnity/{token}")
    def texnity_check(token: str, request: Request):
        """Some senders test a URL with a GET first, some echo a challenge."""
        check(token)
        q = request.query_params
        challenge = q.get("challenge") or q.get("hub.challenge") or q.get("echo")
        return PlainTextResponse(challenge[:200] if challenge else "ok")

    @app.post("/webhooks/texnity/{token}")
    async def texnity_webhook(token: str, request: Request):
        check(token)
        length = request.headers.get("content-length", "")
        if length.isdigit() and int(length) > MAX_BYTES:
            raise HTTPException(413, "too large")
        body = await request.body()
        if len(body) > MAX_BYTES:
            raise HTTPException(413, "too large")
        headers = dict(request.headers)

        def keep() -> tuple[int, str | None, str]:
            with db() as conn:
                return capture(conn, body, headers)

        def process(event_id: int) -> None:
            # As web._accept does: at once, so the chat and its wait exist now;
            # a failure leaves the event pending for the minute tick to retry.
            from . import shop_settings, store

            try:
                with db() as conn:
                    store.process_next(conn, shop_settings.effective(conn, settings_fn()), event_id=event_id)
            except Exception as exc:  # noqa: BLE001
                log.error("texnity event %s not processed yet, the tick retries: %s", event_id, type(exc).__name__)

        try:
            event_id, name, status = await run_in_threadpool(keep)
        except Exception as exc:  # noqa: BLE001
            log.error("could not capture a texnity webhook, asking the sender to retry: %s", type(exc).__name__)
            raise HTTPException(503, "temporarily unavailable")
        # The event name and size only: never the body, it is somebody's message.
        log.info("texnity webhook kept as raw event %s (%s, %s, %d bytes)", event_id, name or "no event name", status, len(body))
        if status == "pending":
            await run_in_threadpool(process, event_id)
        return PlainTextResponse("ok")

    @app.get("/api/texnity")
    def texnity_summary(person: Annotated[dict, Depends(manager)]):
        with db() as conn:
            return summary(conn, settings_fn().texnity_webhook_token)
