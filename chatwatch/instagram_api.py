"""The few Instagram Graph calls a listen-only watchdog makes. All optional:
with no IG_ACCESS_TOKEN nothing here runs and webhooks still work.

* Token upkeep: an Instagram User token lasts 60 days and can be refreshed
  once it is 24 hours old. The worker refreshes it weekly and keeps the new one
  in the ``kv`` table, so the env var only seeds it.
* Username lookup: an IGSID means nothing to staff; ``@username`` does.
* Conversations poll (IG_POLL_SECONDS > 0, experimental): a safety net for
  DMs whose webhook never came. Reports from 2026 say that with Standard Access
  webhooks arrive only for people with a role on the app, while the
  Conversations API still returns the message. Message ids from this API turned
  out to differ from webhook mids, so a message seen both ways was stored
  twice; chatwatch/ig_dedupe pairs the two copies, and the poll keeps only
  messages newer than its last run.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

import httpx
import psycopg

from . import store
from .config import Settings
from .models import INSTAGRAM, LIVE, ContactUpdate, NormalisedBatch, NormalisedMessage
from .normalise import clip, from_iso
from .waits import INBOUND, OUTBOUND

log = logging.getLogger(__name__)

def base(settings: Settings) -> str:
    """graph.facebook.com for Unified login (system-user token), graph.instagram.com
    for Instagram login. Meta stopped offering the latter for new apps by Dec 2026."""
    return settings.ig_graph_base


def unified(settings: Settings) -> bool:
    return "graph.facebook.com" in settings.ig_graph_base
TOKEN_KEY = "ig_access_token"
REFRESHED_KEY = "ig_token_refreshed_at"
POLL_KEY = "ig_poll_since"
REFRESH_EVERY = timedelta(days=7)


def token(conn: psycopg.Connection, settings: Settings) -> str:
    return store.kv_get(conn, TOKEN_KEY) or settings.ig_access_token


def refresh_token_if_due(conn: psycopg.Connection, settings: Settings, now: datetime, client: httpx.Client) -> bool:
    current = token(conn, settings)
    if not current or unified(settings):
        return False  # system-user tokens from Unified login never expire
    last = store.kv_get(conn, REFRESHED_KEY)
    if last and now - datetime.fromisoformat(last) < REFRESH_EVERY:
        return False
    r = client.get(f"{base(settings)}/refresh_access_token", params={"grant_type": "ig_refresh_token", "access_token": current})
    if r.status_code != 200 or "access_token" not in r.json():
        # Too young (< 24h) or already expired; log the API's message, never the token.
        log.warning("instagram token refresh failed: HTTP %s %s", r.status_code, r.json().get("error", {}).get("message", ""))
        store.kv_set(conn, REFRESHED_KEY, (now - REFRESH_EVERY + timedelta(hours=6)).isoformat())  # retry in 6h
        return False
    store.kv_set(conn, TOKEN_KEY, r.json()["access_token"])
    store.kv_set(conn, REFRESHED_KEY, now.isoformat())
    log.info("instagram token refreshed; expires in %s s", r.json().get("expires_in"))
    return True


def lookup_usernames(conn: psycopg.Connection, settings: Settings, client: httpx.Client, limit: int = 5) -> int:
    """Name the Instagram customers currently waiting who have no name yet."""
    tok = token(conn, settings)
    if not tok:
        return 0
    rows = conn.execute(
        "select c.customer_id from conversations c"
        " where c.channel = 'instagram' and c.state = 'waiting'"
        " and not exists (select 1 from contacts ct where ct.channel = 'instagram' and ct.customer_id = c.customer_id)"
        " limit %s",
        (limit,),
    ).fetchall()
    found = 0
    for r in rows:
        igsid = r["customer_id"]
        resp = client.get(f"{base(settings)}/{settings.ig_api_version}/{igsid}", params={"fields": "username,name", "access_token": tok})
        name = None
        if resp.status_code == 200:
            data = resp.json()
            name = ("@" + data["username"]) if data.get("username") else data.get("name")
        # Remember failures too (display_name null) so a bad id is not asked every tick.
        store.apply_batch(
            conn,
            NormalisedBatch(contacts=[ContactUpdate(INSTAGRAM, igsid, name, "profile")]),
            None,
            settings,
        )
        found += 1 if name else 0
    return found


def poll_conversations(conn: psycopg.Connection, settings: Settings, now: datetime, client: httpx.Client) -> int:
    """Fetch recently updated conversations and store any message not yet seen."""
    tok = token(conn, settings)
    if not tok or not settings.ig_account_id:
        return 0
    since_raw = store.kv_get(conn, POLL_KEY)
    since = datetime.fromisoformat(since_raw) if since_raw else now - timedelta(hours=1)
    resp = client.get(
        # A system-user token has no "me" that is the Instagram account: name it.
        f"{base(settings)}/{settings.ig_api_version}/{settings.ig_account_id if unified(settings) else "me"}/conversations",
        params={
            "platform": "instagram",
            "fields": "id,updated_time,messages.limit(10){id,created_time,from,to,message}",
            "limit": 25,
            "access_token": tok,
        },
    )
    if resp.status_code != 200:
        log.warning("instagram poll failed: HTTP %s %s", resp.status_code, resp.json().get("error", {}).get("message", ""))
        return 0
    batch = normalise_conversations(resp.json(), settings.ig_account_id, since)
    with conn.transaction():
        affected = store.apply_batch(conn, batch, None, settings)
        store.kv_set(conn, POLL_KEY, now.isoformat())
    return len(affected)


def normalise_conversations(payload: dict, account_id: str, since: datetime) -> NormalisedBatch:
    batch = NormalisedBatch()
    for conv in payload.get("data") or []:
        updated = from_iso(conv.get("updated_time"))
        if updated is not None and updated < since - timedelta(minutes=5):
            continue
        for m in (conv.get("messages") or {}).get("data") or []:
            sender = m.get("from") or {}
            recipients = (m.get("to") or {}).get("data") or []
            sent_at = from_iso(m.get("created_time"))
            if not m.get("id") or sent_at is None:
                continue
            if sent_at < since - timedelta(minutes=5):
                continue  # older than the last run: the thread's history, not a new message
            outbound = str(sender.get("id")) == account_id
            other = recipients[0] if outbound and recipients else sender
            customer_id = str(other.get("id") or "")
            if not customer_id:
                continue
            batch.messages.append(
                NormalisedMessage(
                    channel=INSTAGRAM,
                    business_id=account_id,
                    customer_id=customer_id,
                    external_id=str(m["id"]),
                    direction=OUTBOUND if outbound else INBOUND,
                    sent_at=sent_at,
                    msg_type="text" if m.get("message") else "attachment",
                    text=clip(m.get("message") or None),
                    origin=LIVE,
                )
            )
            if not outbound and sender.get("username"):
                batch.contacts.append(ContactUpdate(INSTAGRAM, customer_id, "@" + sender["username"], "profile"))
    return batch
