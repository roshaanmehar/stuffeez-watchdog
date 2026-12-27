"""Texnity's endpoint: what it keeps, what it refuses, that message events are
processed into chats while anything else stays captured, and that managers see
shapes, never messages."""

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from chatwatch import metrics, store, texnity, web
from chatwatch.clerk_auth import ClerkVerifier
from chatwatch.config import Settings

from .conftest import APP_ORIGIN, FAKE_PK

pytestmark = pytest.mark.db

TOKEN = "t" * 12 + "0123456789ab"  # 24 characters
URL = f"/webhooks/texnity/{TOKEN}"

# Texnity's real shape (measured 2026-12-27), with made-up values.
EVENT = {
    "event": "message.received",
    "chat_id": 4512345,
    "contact": {"name": "Ali", "number": "923001234567"},
    "message": {
        "id": 15900001,
        "content": "Is the blue hoodie in stock?",
        "location": None,
        "created_at": "2026-12-27T23:23:46+05:00",
        "message_id": "wamid.HBgMOTIzMDAxMjM0NTY3FQIAEhgg",
        "attachments": None,
        "reply_to_id": None,
        "sender_type": "contact",
    },
    "referral": None,
    "instance_id": 366,
}
# An event nobody has looked at yet: kept, never processed.
UNKNOWN = {"event": "chat.opened", "chat_id": 4512345, "data": {"923001234567": {"seen": True}}}


@pytest.fixture
def client(db, env, fake_clerk):
    env.setenv("TEXNITY_WEBHOOK_TOKEN", TOKEN)
    web.SETTINGS = Settings.from_env()
    web._verifier = ClerkVerifier(FAKE_PK, (APP_ORIGIN,), jwks_client=fake_clerk)
    with TestClient(web.app) as c:
        yield c


def rows(db):
    return db.execute("select * from raw_events order by id").fetchall()


def test_nothing_is_open_until_a_long_enough_token_is_set(client, db, env):
    env.setenv("TEXNITY_WEBHOOK_TOKEN", "")
    web.SETTINGS = Settings.from_env()
    assert client.post(URL, content=b"{}").status_code == 404
    env.setenv("TEXNITY_WEBHOOK_TOKEN", "short-token")
    web.SETTINGS = Settings.from_env()
    assert client.post("/webhooks/texnity/short-token", content=b"{}").status_code == 404
    assert rows(db) == []


def test_a_wrong_token_is_refused_and_nothing_is_kept(client, db):
    assert client.post("/webhooks/texnity/" + "x" * 24, content=json.dumps(EVENT)).status_code == 401
    assert client.get("/webhooks/texnity/" + "x" * 24).status_code == 401
    assert rows(db) == []


def test_a_message_event_is_kept_exactly_and_becomes_a_waiting_chat(client, db):
    raw = json.dumps(EVENT, separators=(",", ":")).encode()
    assert client.post(URL, content=raw, headers={"Content-Type": "application/json"}).status_code == 200
    (row,) = rows(db)
    assert (row["provider"], row["status"], row["event_name"]) == ("texnity", "done", "message.received")
    assert row["body_text"].encode() == raw
    (m,) = db.execute("select * from messages").fetchall()
    assert (m["direction"], m["msg_type"], m["text"], m["external_id"]) == (
        "in", "text", "Is the blue hoodie in stock?", "wamid.HBgMOTIzMDAxMjM0NTY3FQIAEhgg")
    c = db.execute("select * from conversations").fetchone()
    assert (c["channel"], c["customer_id"], c["customer_phone"], c["customer_name"], c["state"]) == (
        "whatsapp", "923001234567", "923001234567", "Ali", "waiting")


def test_an_unknown_event_is_kept_exactly_and_never_processed(client, db, settings):
    raw = json.dumps(UNKNOWN, separators=(",", ":")).encode()
    r = client.post(URL, content=raw, headers={
        "Content-Type": "application/json",
        "X-Texnity-Signature": "sha256=abc123",
        "X-Webhook-Timestamp": "1766800000",
        "Authorization": "Bearer should-not-be-kept",
        "Cookie": "session=nope",
    })
    assert r.status_code == 200 and r.text == "ok"
    (row,) = rows(db)
    assert (row["channel"], row["provider"], row["status"]) == ("whatsapp", "texnity", "captured")
    assert row["body_text"].encode() == raw  # the exact bytes, for checking a signature later
    assert row["body"] == UNKNOWN
    assert row["event_name"] == "chat.opened"
    h = row["signature_headers"]
    assert h["x-texnity-signature"] == "sha256=abc123" and h["x-webhook-timestamp"] == "1766800000"
    assert "authorization" not in h and "cookie" not in h
    assert "authorization" in h["header_names"].split(",")  # its name only

    assert store.process_next(db, settings) is False  # 'captured' is never claimed
    assert rows(db)[0]["status"] == "captured"
    assert db.execute("select count(*) as n from messages").fetchone()["n"] == 0


def test_a_body_that_is_not_json_is_still_kept(client, db):
    assert client.post(URL, content=b"event=message.sent&id=1\x00").status_code == 200
    (row,) = rows(db)
    assert row["body"] is None and row["event_name"] is None
    assert row["body_text"].startswith("event=message.sent")


def test_an_oversized_body_is_refused(client, db):
    assert client.post(URL, content=b"x" * (texnity.MAX_BYTES + 1)).status_code == 413
    assert rows(db) == []


def test_a_get_check_or_challenge_is_answered(client):
    assert client.get(URL).text == "ok"
    assert client.get(URL, params={"challenge": "abc"}).text == "abc"


def test_managers_see_counts_and_shapes_never_a_message(client, fake_clerk):
    client.post(URL, content=json.dumps(EVENT), headers={"X-Texnity-Signature": "sha256=abc"})
    client.post(URL, content=json.dumps({**EVENT, "event": "message.sent"}))
    client.post(URL, content=json.dumps(UNKNOWN))
    assert client.get("/api/texnity", headers=fake_clerk.auth("user_a")).status_code == 403
    r = client.get("/api/texnity", headers=fake_clerk.auth("user_boss"))
    assert r.status_code == 200
    d = r.json()
    assert d["ready"] is True and d["events"] == 3
    assert {e["event"]: e["n"] for e in d["by_event"]} == {"message.received": 1, "message.sent": 1, "chat.opened": 1}
    assert "x-texnity-signature" in d["signature_headers"]
    assert d["shapes"]["message.received"]["contact"] == {"name": "string", "number": "string"}
    assert d["shapes"]["chat.opened"]["data"] == {"<key>": {"seen": "boolean"}}
    text = r.text
    for secret in ("hoodie", "923001234567", "Ali", "abc", TOKEN):
        assert secret not in text


def test_message_events_count_as_whatsapp_arriving_and_unknown_ones_do_not(client, db, settings):
    client.post(URL, content=json.dumps(UNKNOWN))
    assert metrics.health(db)["last_whatsapp"] is None
    client.post(URL, content=json.dumps(EVENT))
    assert metrics.health(db)["last_whatsapp"] is not None


def test_captured_events_go_with_the_retention_sweep(client, db, settings):
    client.post(URL, content=json.dumps(EVENT))
    later = store.utcnow() + timedelta(days=settings.raw_event_retention_days + 1)
    assert store.purge(db, settings, later)["raw_events"] == 1


def test_event_names_are_only_ever_short_words():
    assert texnity.event_name({"type": "chat.opened"}) == "chat.opened"
    assert texnity.event_name({"event": {"type": "message.failed"}}) == "message.failed"
    assert texnity.event_name([{"event_type": "message.status_updated"}]) == "message.status_updated"
    assert texnity.event_name({"event": "Hello, is this in stock?"}) is None
    assert texnity.event_name("message.sent") is None


def test_the_silence_alarm_still_rings_while_only_texnity_is_captured(db, settings):
    from dataclasses import replace
    from datetime import datetime, timezone

    from chatwatch.alerts import LogSender
    from chatwatch.worker import sla_tick

    monday_10 = datetime(2026, 12, 21, 5, 0, tzinfo=timezone.utc)  # Lahore
    store.insert_raw_event(db, "instagram", "instagram", {"object": "instagram", "entry": []})
    db.execute("update raw_events set received_at = %s", (monday_10,))
    texnity.capture(db, json.dumps(UNKNOWN).encode(), {"content-type": "application/json"})
    db.execute("update raw_events set received_at = %s where status = 'captured'", (monday_10 + timedelta(hours=2),))
    sender = LogSender()
    sla_tick(db, replace(settings, silence_alert_hours=2), sender, monday_10 + timedelta(hours=2, minutes=1))
    assert "silence" in [b.kind for b in sender.sent]
