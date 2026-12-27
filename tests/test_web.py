"""The HTTP surface: webhook signatures and on-arrival processing, the cron,
Clerk sign-in, approval, the summary, Handled, and push subscriptions."""

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from chatwatch import security, web
from chatwatch.clerk_auth import ClerkVerifier
from chatwatch.config import Settings

from .conftest import APP_ORIGIN, FAKE_PK

pytestmark = pytest.mark.db

FIX = Path(__file__).parent / "fixtures"
WA = {"X-Chatwatch-Token": "test-token"}


@pytest.fixture
def client(db, env, fake_clerk):
    web.SETTINGS = Settings.from_env()
    web._verifier = ClerkVerifier(FAKE_PK, (APP_ORIGIN,), jwks_client=fake_clerk)
    with TestClient(web.app) as c:
        yield c


def reload(env_change=None):
    web.SETTINGS = Settings.from_env()


def body(name):
    return (FIX / name).read_bytes()


def recent_inbound():
    payload = json.loads(body("wa_meta_inbound.json"))
    ten_minutes_ago = str(int(time.time()) - 600)
    for m in payload["entry"][0]["changes"][0]["value"]["messages"]:
        m["timestamp"] = ten_minutes_ago
    return json.dumps(payload).encode()


def one(db, sql, *params):
    return db.execute(sql, params).fetchone()


# -- webhooks -----------------------------------------------------------------


def test_webhook_is_stored_and_processed_on_arrival(client, db):
    assert client.post("/webhooks/whatsapp", content=body("wa_meta_inbound.json")).status_code == 401
    r = client.post("/webhooks/whatsapp", content=body("wa_meta_inbound.json"), headers=WA)
    assert r.status_code == 200 and r.text == "ok"
    assert one(db, "select status from raw_events")["status"] == "done"
    assert one(db, "select state from conversations")["state"] == "waiting"


def test_a_processing_failure_still_answers_200_and_leaves_it_for_the_cron(client, db, monkeypatch):
    def boom(*a, **k):
        raise ValueError("bug")

    monkeypatch.setattr(web.store, "normalise", boom)
    r = client.post("/webhooks/whatsapp", content=body("wa_meta_inbound.json"), headers=WA)
    assert r.status_code == 200
    assert one(db, "select status, attempts from raw_events")["status"] == "pending"


def test_ycloud_signature(db, env, fake_clerk):
    env.setenv("WA_PROVIDER", "ycloud")
    env.setenv("WA_SIGNING_SECRET", "whsec_x")
    web.SETTINGS = Settings.from_env()
    with TestClient(web.app) as c:
        event = json.dumps(json.loads(body("wa_ycloud_events.json"))[0]).encode()
        sig = security.sign_ycloud(event, "whsec_x", 1797829200)
        assert c.post("/webhooks/whatsapp", content=event, headers={"YCloud-Signature": sig}).status_code == 200
        assert c.post("/webhooks/whatsapp", content=event + b" ", headers={"YCloud-Signature": sig}).status_code == 401
    assert one(db, "select provider, status from raw_events")["provider"] == "ycloud"
    assert one(db, "select count(*) as n from messages")["n"] == 1


def test_quarantine_keeps_a_bad_signature_unprocessed_and_still_processes_good_ones(db, env):
    env.setenv("WA_PROVIDER", "ycloud")
    env.setenv("WA_SIGNING_SECRET", "whsec_x")
    env.setenv("WA_SIGNATURE_MODE", "quarantine")
    web.SETTINGS = Settings.from_env()
    event = json.dumps(json.loads(body("wa_ycloud_events.json"))[0]).encode()
    with TestClient(web.app) as c:
        bad = c.post("/webhooks/whatsapp", content=event, headers={"YCloud-Signature": "t=1,s=deadbeef", "X-Webhook-Endpoint-ID": "ep_1"})
        assert bad.status_code == 200  # kept, so YCloud does not give up on the history
        good = c.post("/webhooks/whatsapp", content=event, headers={"YCloud-Signature": security.sign_ycloud(event, "whsec_x", 1797829200)})
        assert good.status_code == 200
        assert c.get("/healthz").json()["quarantined"] == 1
    q = one(db, "select body, body_text, signature_headers, status from raw_events where status = 'quarantined'")
    assert q["body"] is None and q["body_text"].encode() == event  # exact bytes, for re-verifying later
    assert q["signature_headers"]["ycloud-signature"] == "t=1,s=deadbeef"
    assert one(db, "select count(*) as n from messages")["n"] == 1  # only the verified one


def test_enforce_still_refuses_a_bad_signature(db, env):
    env.setenv("WA_PROVIDER", "ycloud")
    env.setenv("WA_SIGNING_SECRET", "whsec_x")
    web.SETTINGS = Settings.from_env()
    with TestClient(web.app) as c:
        assert c.post("/webhooks/whatsapp", content=b"{}", headers={"YCloud-Signature": "t=1,s=00"}).status_code == 401
    assert one(db, "select count(*) as n from raw_events")["n"] == 0


def test_instagram_signed_with_either_secret(client, db):
    b = body("ig_events.json")
    for secret in ("meta-secret", "ig-secret"):
        assert client.post("/webhooks/instagram", content=b, headers={"X-Hub-Signature-256": security.sign_meta(b, secret)}).status_code == 200
    assert client.post("/webhooks/instagram", content=b, headers={"X-Hub-Signature-256": security.sign_meta(b, "no")}).status_code == 401


def test_verification_handshake(client):
    ok = client.get("/webhooks/instagram", params={"hub.mode": "subscribe", "hub.verify_token": "ig-verify", "hub.challenge": "12345"})
    assert ok.status_code == 200 and ok.text == "12345"
    assert client.get("/webhooks/instagram", params={"hub.mode": "subscribe", "hub.verify_token": "x", "hub.challenge": "1"}).status_code == 403


# -- the clock -------------------------------------------------------------------


def test_cron_needs_the_secret_and_reports_its_work(client, db):
    assert client.get("/api/cron/tick").status_code == 401
    assert client.get("/api/cron/tick", headers={"Authorization": "Bearer wrong"}).status_code == 401
    r = client.get("/api/cron/tick", headers={"Authorization": "Bearer cron-secret"})
    assert r.status_code == 200 and set(r.json()) == {"retried", "alerts", "purged", "replies"}
    assert client.get("/healthz").status_code == 200  # the tick beat


def test_the_cron_runs_the_instagram_part_of_the_tick(client, monkeypatch):
    # It was skipped on every production tick because no web client was passed.
    from chatwatch import worker

    seen = []
    monkeypatch.setattr(worker, "tick", lambda conn, settings, http=None, **kw: seen.append(http) or {"retried": 0, "alerts": {}, "purged": {}})
    monkeypatch.setattr(web, "tick", worker.tick)
    assert client.get("/api/cron/tick", headers={"Authorization": "Bearer cron-secret"}).status_code == 200
    assert len(seen) == 1 and seen[0] is not None


def test_health_is_503_before_any_tick(client):
    assert client.get("/healthz").status_code == 503


# -- sign-in and approval ----------------------------------------------------------


def test_api_needs_a_valid_clerk_session(client, fake_clerk):
    assert client.get("/api/me").status_code == 401
    other = __import__("cryptography.hazmat.primitives.asymmetric.rsa", fromlist=["rsa"]).generate_private_key(65537, 2048)
    assert client.get("/api/me", headers=fake_clerk.auth("user_a", key=other)).status_code == 401  # forged
    assert client.get("/api/me", headers=fake_clerk.auth("user_a", ttl=-120)).status_code == 401  # expired
    assert client.get("/api/me", headers=fake_clerk.auth("user_a", iss="https://other.clerk.test")).status_code == 401
    assert client.get("/api/me", headers=fake_clerk.auth("user_a", azp="https://evil.test")).status_code == 401
    r = client.get("/api/me", headers=fake_clerk.auth("user_a"))
    assert r.status_code == 200 and r.json()["status"] == "pending"


def test_pending_person_sees_nothing_until_a_manager_approves(client, fake_clerk):
    staff, boss = fake_clerk.auth("user_a"), fake_clerk.auth("user_boss")
    client.post("/api/me", json={"display_name": "Ali"}, headers=staff)
    assert client.get("/api/summary", headers=staff).status_code == 403
    assert client.get("/api/team", headers=staff).status_code == 403
    assert client.get("/api/me", headers=boss).json()["role"] == "manager"  # bootstrap manager
    members = client.get("/api/team", headers=boss).json()["members"]
    assert [(m["clerk_user_id"], m["status"], m["display_name"]) for m in members if m["clerk_user_id"] == "user_a"] == [("user_a", "pending", "Ali")]
    assert client.post("/api/team/user_a", json={"action": "approve-staff"}, headers=boss).status_code == 200
    assert client.get("/api/summary", headers=staff).status_code == 200
    assert client.get("/api/team", headers=staff).status_code == 403  # staff, not manager
    assert client.post("/api/team/user_boss", json={"action": "remove"}, headers=boss).status_code == 409  # not yourself
    assert client.post("/api/team/user_a", json={"action": "remove"}, headers=boss).status_code == 200
    assert client.get("/api/summary", headers=staff).status_code == 403


def test_summary_lists_the_waiting_chat_with_a_whatsapp_link_and_no_message_text(client, fake_clerk, db):
    client.post("/webhooks/whatsapp", content=recent_inbound(), headers=WA)
    d = client.get("/api/summary", headers=fake_clerk.auth("user_boss")).json()
    (w,) = d["waiting"]
    assert w["label"] == "Ayesha (••4567)" and w["open_url"] == "https://wa.me/923001234567"
    assert "Assalam" not in json.dumps(d)
    assert client.post(f"/api/conversations/{w['conversation_id']}/dismiss", headers=fake_clerk.auth("user_boss")).json() == {"dismissed": True}
    d = client.get("/api/summary", headers=fake_clerk.auth("user_boss")).json()
    assert d["waiting"] == [] and d["response_times"]["all"]["dismissed"] == 1


# -- push subscriptions --------------------------------------------------------------

SUB = {"endpoint": "https://fcm.googleapis.com/fcm/send/abc", "keys": {"p256dh": "BPk", "auth": "xyz"}}


def test_push_subscribe_and_test_send(client, fake_clerk, db, monkeypatch):
    boss = fake_clerk.auth("user_boss")
    assert client.post("/api/push/subscribe", json={"endpoint": "http://not-https"}, headers=boss).status_code == 400
    assert client.post("/api/push/subscribe", json=SUB, headers=boss).json() == {"subscribed": True}
    assert client.post("/api/push/subscribe", json=SUB, headers=boss).status_code == 200  # same phone again
    assert one(db, "select count(*) as n from push_subscriptions")["n"] == 1
    sent = []
    monkeypatch.setattr("chatwatch.push.webpush", lambda **kw: sent.append(kw))
    r = client.post("/api/push/test", headers=boss)
    assert r.json() == {"delivered": 1}
    assert json.loads(sent[0]["data"])["title"] == "Test alert"
    client.post("/api/push/unsubscribe", json={"endpoint": SUB["endpoint"]}, headers=boss)
    assert one(db, "select count(*) as n from push_subscriptions")["n"] == 0


def test_the_app_and_its_config_are_served(client):
    page = client.get("/")
    assert page.status_code == 200 and "/static/brand/stuffeez-wordmark.png" in page.text
    assert "{{v}}" not in page.text  # asset URLs carry the content hash
    assert client.get("/static/fonts/onest-latin.woff2").status_code == 200
    cfg = client.get("/app-config.js").text
    assert FAKE_PK in cfg and "clerk.example.test" in cfg and "test-public" in cfg
    assert "test-private" not in cfg and "cron-secret" not in cfg  # only public values
    sw = client.get("/sw.js")
    assert sw.status_code == 200 and sw.headers["service-worker-allowed"] == "/"
    assert client.get("/manifest.webmanifest").json()["display"] == "standalone"
    assert client.get("/static/icon-192.png").status_code == 200
