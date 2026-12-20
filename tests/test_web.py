"""The HTTP surface: signatures, the verification handshake, dashboard auth, health."""

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from chatwatch import security, store
from chatwatch.web import app, form_token

pytestmark = pytest.mark.db

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def client(db, env):
    with TestClient(app) as c:
        yield c


def body(name):
    return (FIX / name).read_bytes()


def count(db, status=None):
    sql = "select count(*) as n from raw_events" + (" where status = %s" if status else "")
    return db.execute(sql, (status,) if status else ()).fetchone()["n"]


def test_whatsapp_360dialog_needs_the_shared_token(client, db):
    b = body("wa_meta_inbound.json")
    assert client.post("/webhooks/whatsapp", content=b).status_code == 401
    assert client.post("/webhooks/whatsapp", content=b, headers={"X-Chatwatch-Token": "wrong"}).status_code == 401
    r = client.post("/webhooks/whatsapp", content=b, headers={"X-Chatwatch-Token": "test-token"})
    assert r.status_code == 200 and r.text == "ok"
    assert count(db) == 1


def test_whatsapp_360dialog_signature_when_configured(client, db, env):
    env.setenv("WA_SIGNING_SECRET", "platform-secret")
    with TestClient(app) as c:
        b = body("wa_meta_inbound.json")
        good = {"X-Chatwatch-Token": "test-token", "x-360dialog-signature": security.sign_360dialog(b, "platform-secret")}
        assert c.post("/webhooks/whatsapp", content=b, headers=good).status_code == 200
        bad = {**good, "x-360dialog-signature": security.sign_360dialog(b, "other")}
        assert c.post("/webhooks/whatsapp", content=b, headers=bad).status_code == 401


def test_whatsapp_ycloud_signature(db, env):
    env.setenv("WA_PROVIDER", "ycloud")
    env.setenv("WA_SIGNING_SECRET", "whsec_x")
    with TestClient(app) as c:
        event = json.dumps(json.loads(body("wa_ycloud_events.json"))[0]).encode()
        sig = security.sign_ycloud(event, "whsec_x", 1797829200)
        assert c.post("/webhooks/whatsapp", content=event, headers={"YCloud-Signature": sig}).status_code == 200
        assert c.post("/webhooks/whatsapp", content=event + b" ", headers={"YCloud-Signature": sig}).status_code == 401
    store.process_next(db, __import__("chatwatch.config", fromlist=["Settings"]).Settings.from_env())
    assert db.execute("select provider from raw_events").fetchone()["provider"] == "ycloud"


def test_instagram_signed_with_either_secret(client, db):
    b = body("ig_events.json")
    for secret in ("meta-secret", "ig-secret"):
        r = client.post("/webhooks/instagram", content=b, headers={"X-Hub-Signature-256": security.sign_meta(b, secret)})
        assert r.status_code == 200
    r = client.post("/webhooks/instagram", content=b, headers={"X-Hub-Signature-256": security.sign_meta(b, "nope")})
    assert r.status_code == 401
    assert count(db) == 2


def test_signed_but_not_json_is_400(client):
    b = b"not json"
    r = client.post("/webhooks/instagram", content=b, headers={"X-Hub-Signature-256": security.sign_meta(b, "ig-secret")})
    assert r.status_code == 400


def test_verification_handshake(client):
    ok = client.get("/webhooks/instagram", params={"hub.mode": "subscribe", "hub.verify_token": "ig-verify", "hub.challenge": "12345"})
    assert ok.status_code == 200 and ok.text == "12345"
    bad = client.get("/webhooks/instagram", params={"hub.mode": "subscribe", "hub.verify_token": "x", "hub.challenge": "1"})
    assert bad.status_code == 403
    wa = client.get("/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "wa-verify", "hub.challenge": "9"})
    assert wa.text == "9"


def test_dashboard_requires_the_password(client):
    assert client.get("/").status_code == 401
    assert client.get("/", auth=("admin", "wrong")).status_code == 401
    r = client.get("/", auth=("admin", "pw"))
    assert r.status_code == 200 and "Chat watchdog" in r.text
    assert client.get("/api/summary").status_code == 401


def test_dashboard_shows_a_waiting_chat_and_dismiss_needs_the_form_token(client, db, settings):
    payload = json.loads(body("wa_meta_inbound.json"))
    ten_minutes_ago = str(int(time.time()) - 600)
    for m in payload["entry"][0]["changes"][0]["value"]["messages"]:
        m["timestamp"] = ten_minutes_ago
    b = json.dumps(payload).encode()
    client.post("/webhooks/whatsapp", content=b, headers={"X-Chatwatch-Token": "test-token"})
    while store.process_next(db, settings):
        pass
    page = client.get("/", auth=("admin", "pw")).text
    assert "Ayesha" in page and "••4567" in page
    assert "Assalam" not in page  # message text never appears on the dashboard
    conv = db.execute("select id from conversations").fetchone()["id"]
    forged = client.post(f"/conversations/{conv}/dismiss", data={"token": "x"}, auth=("admin", "pw"), follow_redirects=False)
    assert forged.status_code == 403
    ok = client.post(f"/conversations/{conv}/dismiss", data={"token": form_token(conv)}, auth=("admin", "pw"), follow_redirects=False)
    assert ok.status_code == 303
    assert db.execute("select state from conversations").fetchone()["state"] == "answered"
    summary = client.get("/api/summary", auth=("admin", "pw")).json()
    assert summary["waiting"] == [] and summary["response_times"]["all"]["dismissed"] == 1


def test_health_reports_a_missing_worker(client, db):
    r = client.get("/healthz")
    assert r.status_code == 503 and r.json()["worker_seconds_ago"] is None
    db.execute("insert into worker_heartbeat (name, beat_at) values ('worker', now())")
    assert client.get("/healthz").status_code == 200
