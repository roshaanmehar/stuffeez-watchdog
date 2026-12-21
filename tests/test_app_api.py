"""The chat screen, On it (from the app and from a notification), shop settings,
Numbers, media and the public pages."""

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from chatwatch import push, web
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


def recent_chat(client):
    payload = json.loads((FIX / "wa_meta_inbound.json").read_bytes())
    for m in payload["entry"][0]["changes"][0]["value"]["messages"]:
        m["timestamp"] = str(int(time.time()) - 600)
    client.post("/webhooks/whatsapp", content=json.dumps(payload).encode(), headers=WA)


def test_chat_screen_shows_full_number_and_every_message(client, fake_clerk, db):
    recent_chat(client)
    boss = fake_clerk.auth("user_boss")
    cid = client.get("/api/summary", headers=boss).json()["waiting"][0]["conversation_id"]
    d = client.get(f"/api/conversations/{cid}", headers=boss).json()
    assert d["conversation"]["phone"] == "923001234567" and d["conversation"]["name"] == "Ayesha"
    assert "+923001234567" in d["conversation"]["label"]  # the full number, for staff
    assert [m["msg_type"] for m in d["messages"]] == ["text", "image"]
    assert d["messages"][0]["text"].startswith("Assalam") and d["messages"][1]["has_media"] is False  # no signed link in this format
    assert client.get("/api/conversations/999999", headers=boss).status_code == 404
    assert client.get(f"/api/conversations/{cid}", headers=fake_clerk.auth("user_stranger")).status_code == 403


def test_media_comes_from_the_signed_link_on_the_server(client, fake_clerk, db, monkeypatch):
    import httpx

    from chatwatch import web_more

    recent_chat(client)
    boss = fake_clerk.auth("user_boss")
    mid = db.execute("select id from messages where media_id is not null").fetchone()["id"]
    assert client.get(f"/api/media/{mid}", headers=boss).status_code == 404  # Meta format: no link to fetch
    link = "https://api.ycloud.com/v2/whatsapp/media/download/abc?sig=s&payload=p"
    db.execute("update messages set media_url = %s where id = %s", (link, mid))
    cid = db.execute("select conversation_id from messages where id = %s", (mid,)).fetchone()["conversation_id"]
    msgs = client.get(f"/api/conversations/{cid}", headers=boss).json()["messages"]
    assert [m["has_media"] for m in msgs] == [False, True] and "media_url" not in msgs[1]  # the link stays on the server
    fetched = []
    monkeypatch.setattr(web_more.httpx, "get", lambda url, **kw: fetched.append(url) or httpx.Response(200, content=b"JPEG", headers={"content-type": "image/jpeg"}))
    r = client.get(f"/api/media/{mid}", headers=boss)
    assert r.status_code == 200 and r.content == b"JPEG" and r.headers["content-type"] == "image/jpeg" and fetched == [link]
    assert client.get(f"/api/media/{mid}", headers=fake_clerk.auth("user_stranger")).status_code == 403
    db.execute("update messages set media_url = 'https://evil.example/x' where id = %s", (mid,))
    assert client.get(f"/api/media/{mid}", headers=boss).status_code == 404  # only YCloud's own links


def test_on_it_from_the_app_and_from_a_signed_notification_link(client, fake_clerk, db):
    recent_chat(client)
    boss = fake_clerk.auth("user_boss")
    client.get("/api/me", headers=boss)  # makes the manager row
    cid = client.get("/api/summary", headers=boss).json()["waiting"][0]["conversation_id"]
    assert client.post(f"/api/conversations/{cid}/ack", headers=boss).json() == {"acked": True}
    row = client.get("/api/summary", headers=boss).json()["waiting"][0]
    assert row["acked_by"] == "Someone" and row["preview"] == "yeh wala"

    exp = int(time.time()) + 600
    sig = push.ack_signature("cron-secret", cid, "user_boss", exp)
    assert client.post(f"/api/ack?c={cid}&u=user_boss&e={exp}&t={sig}").status_code == 200
    assert client.post(f"/api/ack?c={cid}&u=user_boss&e={exp}&t=forged").status_code == 403
    old = int(time.time()) - 1
    assert client.post(f"/api/ack?c={cid}&u=user_boss&e={old}&t={push.ack_signature('cron-secret', cid, 'user_boss', old)}").status_code == 403
    assert db.execute("select count(*) as n from acknowledgements").fetchone()["n"] == 2


def test_only_managers_change_settings_and_bad_values_change_nothing(client, fake_clerk, db):
    boss, staff = fake_clerk.auth("user_boss"), fake_clerk.auth("user_a")
    client.get("/api/me", headers=staff)
    client.post("/api/team/user_a", json={"action": "approve-staff"}, headers=boss)
    assert client.get("/api/settings", headers=staff).json()["can_edit"] is False
    assert client.put("/api/settings", json={"sla_staff_seconds": 300}, headers=staff).status_code == 403
    r = client.put("/api/settings", json={"sla_staff_seconds": 300, "business_hours_spec": "mon-sat 11:00-21:00"}, headers=boss)
    assert r.status_code == 200 and r.json()["values"]["sla_staff_seconds"] == 300
    bad = client.put("/api/settings", json={"sla_staff_seconds": 60, "business_hours_spec": "funday 1-2"}, headers=boss)
    assert bad.status_code == 400 and "Opening hours" in bad.json()["detail"]
    assert client.get("/api/settings", headers=boss).json()["values"]["sla_staff_seconds"] == 300  # unchanged
    assert client.get("/api/summary", headers=boss).json()["thresholds"]["staff_seconds"] == 300  # read everywhere


def test_numbers(client, fake_clerk, db):
    recent_chat(client)
    d = client.get("/api/numbers?days=7", headers=fake_clerk.auth("user_boss")).json()
    assert len(d["daily"]) == 7 and len(d["heatmap"]) == 7 and len(d["heatmap"][0]) == 24
    assert d["today"]["waiting_now"] == 1 and sum(map(sum, d["heatmap"])) == 1


def test_public_pages(client):
    assert "Privacy for customer chats" in client.get("/privacy").text
    assert "Deleting your data" in client.get("/data-deletion").text
