"""Proof that alerts are quick: a delivery per phone, the phone's signed
receipts, a chat's alert timeline, the Speed view's verdicts, the timed test
alert, and retention."""

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pywebpush import WebPushException

from chatwatch import deliveries, push, store, team, web
from chatwatch.alerts import AlertBatch, AlertItem
from chatwatch.clerk_auth import ClerkVerifier
from chatwatch.config import Settings
from chatwatch.push import WebPushSender
from chatwatch.worker import tick

from .conftest import APP_ORIGIN, FAKE_PK

pytestmark = pytest.mark.db

SECRET = "cron-secret"  # conftest's CRON_SECRET
ANDROID = "Mozilla/5.0 (Linux; Android 14; SM-A546E) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36"
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.2 Mobile/15E148 Safari/604.1"
T0 = datetime(2026, 12, 21, 5, 0, tzinfo=timezone.utc)  # the fixture's message, Monday 10:00 in Lahore
BATCH = AlertBatch(kind="staff", title="Waiting 2m: Ayesha", items=(AlertItem("whatsapp", "Ayesha", 130, 7),))


class Recorder:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail or {}

    def __call__(self, **kw):
        self.calls.append(kw)
        status = self.fail.get(kw["subscription_info"]["endpoint"])
        if status:
            raise WebPushException("nope", response=type("R", (), {"status_code": status})())
        return type("Response", (), {"status_code": 201})()


def add(db, who, role="staff", ua=ANDROID, name=None, phones=1):
    db.execute("insert into staff (clerk_user_id, role, status, display_name) values (%s, %s, 'active', %s)", (who, role, name))
    for i in range(phones):
        team.save_subscription(db, who, {"endpoint": f"https://push.test/{who}/{i}", "keys": {"p256dh": "k", "auth": "a"}}, ua)


def sender(db, rec, at=T0, **kw):
    return WebPushSender(db, "priv", "mailto:x@example.com", send_fn=rec, ack_secret=SECRET, clock=lambda: at, **kw)


def receipt(db, key, event, at, action=None):
    db.execute("insert into alert_receipts (delivery_key, event, action, received_at) values (%s, %s, %s, %s)",
               (key, event, action, at))


def deliveries_rows(db):
    return db.execute("select * from alert_deliveries order by id").fetchall()


# -- recording -------------------------------------------------------------------------------------


def test_each_phone_gets_its_own_signed_receipt_link_and_a_delivery_row(db):
    add(db, "s1", name="Ayesha", ua=ANDROID)
    add(db, "s2", name="Bilal", ua=IPHONE)
    rec = Recorder()
    assert sender(db, rec).send(BATCH) == 2
    rows = deliveries_rows(db)
    assert [(r["clerk_user_id"], r["device"], r["kind"], r["conversation_id"], r["push_status"], r["error"]) for r in rows] == [
        ("s1", "Android, Chrome", "staff", 7, 201, None), ("s2", "iPhone, Safari", "staff", 7, 201, None),
    ]
    assert all(r["sent_at"] == T0 and r["push_ms"] is not None for r in rows)
    urls = [json.loads(c["data"])["receipt_url"] for c in rec.calls]
    assert len(set(urls)) == 2
    for row, url in zip(rows, urls):
        q = dict(part.split("=", 1) for part in url.split("?")[1].split("&"))
        assert q["k"] == row["delivery_key"] and deliveries.receipt_ok(SECRET, q["k"], q["t"])
        assert not deliveries.receipt_ok("other-secret", q["k"], q["t"])


def test_a_refused_phone_is_recorded_and_a_gone_one_kept_in_the_history(db):
    add(db, "s1", phones=3)
    rec = Recorder(fail={"https://push.test/s1/0": 410, "https://push.test/s1/1": 500})
    assert sender(db, rec).send(BATCH) == 1
    rows = deliveries_rows(db)
    assert [r["error"] for r in rows] == ["HTTP 410", "HTTP 500", None]
    assert rows[0]["subscription_id"] is None  # the subscription went, the delivery stays
    assert db.execute("select count(*) as n from push_subscriptions").fetchone()["n"] == 2


def test_nothing_is_recorded_when_no_receipt_could_come_back(db):
    add(db, "s1")
    WebPushSender(db, "priv", "mailto:x", send_fn=Recorder()).send(BATCH)  # no secret to sign with
    assert deliveries_rows(db) == []


def test_device_labels():
    assert deliveries.device_label(ANDROID) == "Android, Chrome"
    assert deliveries.device_label(IPHONE) == "iPhone, Safari"
    assert deliveries.device_label("Mozilla/5.0 (Linux; Android 13) SamsungBrowser/24.0 Chrome/117.0 Mobile Safari/537.36") == "Android, Samsung Internet"
    assert deliveries.device_label("Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0 Safari/537.36 Edg/131.0") == "Windows, Edge"
    assert deliveries.device_label(None) == "Unknown device"


# -- the receipt endpoint --------------------------------------------------------------------------


@pytest.fixture
def client(db, env, fake_clerk, monkeypatch):
    web.SETTINGS = Settings.from_env()
    web._verifier = ClerkVerifier(FAKE_PK, (APP_ORIGIN,), jwks_client=fake_clerk)
    rec = Recorder()
    monkeypatch.setattr(push, "webpush", rec)
    with TestClient(web.app) as c:
        c.recorder = rec
        yield c


def test_a_phone_reports_shown_and_tapped_once_each_with_a_valid_signature(client, db):
    key = deliveries.new_key()
    url = deliveries.receipt_url(SECRET, key)
    assert client.post(url + "&e=shown&at=1766800000123").status_code == 204
    assert client.post(url + "&e=shown").status_code == 204  # a repeat changes nothing
    assert client.post(url + "&e=tapped&a=ack").status_code == 204
    assert client.post(url.replace("t=", "t=0") + "&e=shown").status_code == 403  # forged
    assert client.post(url + "&e=deleted").status_code == 403
    rows = db.execute("select event, action, phone_at from alert_receipts order by id").fetchall()
    assert [(r["event"], r["action"]) for r in rows] == [("shown", None), ("tapped", "ack")]
    assert rows[0]["phone_at"] == datetime(2025, 12, 27, 1, 46, 40, 123000, tzinfo=timezone.utc)


def test_the_service_worker_add_on_is_served_uncached(client):
    r = client.get("/alerts-sw.js")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache" and "alertShown" in r.text
    assert 'importScripts("/alerts-sw.js")' in (Path(web.STATIC) / "sw.js").read_text(encoding="utf-8")


# -- the timeline ------------------------------------------------------------------------------------


def test_a_chats_timeline_shows_every_step_and_every_phone(db, settings, client, fake_clerk):
    add(db, "s1", name="Ayesha", ua=ANDROID)
    add(db, "s2", name="Bilal", ua=IPHONE)
    payload = json.loads((Path(__file__).parent / "fixtures" / "wa_meta_inbound.json").read_text(encoding="utf-8"))
    store.insert_raw_event(db, "whatsapp", "360dialog", payload)
    db.execute("update raw_events set received_at = %s", (T0,))
    s = replace(settings, alerts_enabled=True)
    at = T0 + timedelta(minutes=2, seconds=5)
    assert tick(db, s, now=at, sender=sender(db, Recorder(), at=at + timedelta(seconds=1)))["alerts"] == {"staff": 1}
    conv = db.execute("select id from conversations").fetchone()["id"]
    keys = {r["clerk_user_id"]: r["delivery_key"] for r in deliveries_rows(db)}
    receipt(db, keys["s1"], "shown", at + timedelta(seconds=2.4))
    receipt(db, keys["s1"], "tapped", at + timedelta(seconds=20), "ack")
    db.execute("insert into acknowledgements (conversation_id, clerk_user_id, acked_at) values (%s, 's1', %s)",
               (conv, at + timedelta(seconds=20)))

    r = client.get(f"/api/conversations/{conv}/timeline", headers=fake_clerk.auth("user_boss"))
    t = r.json()["timeline"]
    assert t["started_at"].startswith("2026-12-21T05:00:00")
    (alert,) = t["alerts"]
    assert alert["kind"] == "staff" and alert["recipients"] == 2
    by_name = {p["name"]: p for p in alert["phones"]}
    assert by_name["Ayesha"]["shown_seconds"] == 1.4 and by_name["Ayesha"]["tapped_seconds"] == 19.0
    assert by_name["Ayesha"]["tap_action"] == "ack" and by_name["Ayesha"]["device"] == "Android, Chrome"
    assert by_name["Bilal"]["shown_seconds"] is None and by_name["Bilal"]["accepted"] is True
    assert [a["name"] for a in t["acks"]] == ["Ayesha"]
    assert client.get(f"/api/conversations/{conv}/timeline").status_code == 401


def test_a_chat_that_never_waited_has_no_timeline(db):
    assert deliveries.timeline(db, 12345) is None


# -- the Speed view ---------------------------------------------------------------------------------


def test_the_speed_view_times_each_phone_and_names_the_fix(db):
    add(db, "s1", name="Ayesha", ua=ANDROID)
    add(db, "s2", name="Bilal", ua=IPHONE)
    add(db, "s3", name="Chand", ua=ANDROID)
    add(db, "s4", name="Dua", ua=ANDROID)
    now = T0 + timedelta(hours=3)
    for i, delay in enumerate((1.2, 2.0, 3.1, 90.0)):  # Ayesha: all shown, one slow
        at = T0 + timedelta(minutes=10 * i)
        sender(db, Recorder(), at=at, only_user="s1").send(BATCH)
        receipt(db, deliveries_rows(db)[-1]["delivery_key"], "shown", at + timedelta(seconds=delay))
    sender(db, Recorder(), at=now - timedelta(minutes=2), only_user="s1").send(BATCH)  # still on its way: not missed yet
    for i in range(4):  # Bilal: shown once in four
        at = T0 + timedelta(minutes=10 * i)
        sender(db, Recorder(), at=at, only_user="s2").send(BATCH)
        if i == 0:
            receipt(db, deliveries_rows(db)[-1]["delivery_key"], "shown", at + timedelta(seconds=4))
    sender(db, Recorder(), at=T0, only_user="s3").send(BATCH)  # Chand: reached, not allowed to show
    receipt(db, deliveries_rows(db)[-1]["delivery_key"], "not_shown", T0 + timedelta(seconds=1))
    with pytest.raises(RuntimeError):  # Dua: the push service refuses
        sender(db, Recorder(fail={"https://push.test/s4/0": 403}), at=T0, only_user="s4").send(BATCH)

    phones = {p["name"]: p for p in deliveries.speed(db, T0 - timedelta(days=1), now)}
    a = phones["Ayesha"]
    assert (a["sent"], a["shown"], a["missed"], a["typical"], a["slowest"], a["tone"]) == (5, 4, 0, 2.5, 90.0, "good")
    b = phones["Bilal"]
    assert (b["sent"], b["shown"], b["missed"], b["tone"]) == (4, 1, 3, "bad")
    assert "Focus and Low Power Mode" in b["advice"]
    c = phones["Chand"]
    assert (c["not_shown"], c["tone"]) == (1, "bad") and "notifications for this site are turned off" in c["advice"]
    d = phones["Dua"]
    assert (d["refused"], d["missed"], d["tone"]) == (1, 0, "bad") and "refused every alert" in d["advice"]


def test_slow_phones_are_told_why(db):
    add(db, "s1", ua=ANDROID)
    for i in range(3):
        at = T0 + timedelta(minutes=10 * i)
        sender(db, Recorder(), at=at).send(BATCH)
        receipt(db, deliveries_rows(db)[-1]["delivery_key"], "shown", at + timedelta(seconds=45))
    (p,) = deliveries.speed(db, T0 - timedelta(days=1), T0 + timedelta(hours=1))
    assert p["tone"] == "warn" and "Battery, choose Unrestricted" in p["advice"]


def test_only_managers_see_the_speed_view(client, fake_clerk):
    assert client.get("/api/speed", headers=fake_clerk.auth("user_a")).status_code == 403
    r = client.get("/api/speed", headers=fake_clerk.auth("user_boss"))
    d = r.json()
    assert r.status_code == 200 and (d["days"], d["phones"]) == (7, [])
    assert d["clock"] == {"due_at": None, "poked_at": None, "last_run_at": None}


# -- the timed test alert ---------------------------------------------------------------------------


def test_a_test_alert_goes_to_this_phone_and_reports_how_long_it_took(client, db, fake_clerk):
    boss = fake_clerk.auth("user_boss")
    client.get("/api/me", headers=boss)  # made a manager on first sign-in
    for i in range(2):
        team.save_subscription(db, "user_boss", {"endpoint": f"https://push.test/boss/{i}", "keys": {"p256dh": "k", "auth": "a"}}, ANDROID)
    r = client.post("/api/alerts/test", json={"endpoint": "https://push.test/boss/1"}, headers=boss)
    assert r.status_code == 200 and r.json()["delivered"] == 1
    (key,) = r.json()["keys"]
    assert [c["subscription_info"]["endpoint"] for c in client.recorder.calls] == ["https://push.test/boss/1"]
    row = db.execute("select kind, sent_at from alert_deliveries where delivery_key = %s", (key,)).fetchone()
    assert row["kind"] == "test"

    assert client.get(f"/api/alerts/test/{key}", headers=boss).json()["shown_seconds"] is None
    receipt(db, key, "shown", row["sent_at"] + timedelta(seconds=1.8))
    assert client.get(f"/api/alerts/test/{key}", headers=boss).json()["shown_seconds"] == 1.8
    assert client.get(f"/api/alerts/test/{key}", headers=fake_clerk.auth("user_a")).status_code == 403  # not approved
    assert client.post("/api/alerts/test", json={"endpoint": "https://push.test/nobody"}, headers=boss).status_code == 409


# -- retention ---------------------------------------------------------------------------------------


def test_deliveries_and_receipts_go_with_the_alerts(db, settings):
    add(db, "s1")
    sender(db, Recorder()).send(BATCH)
    receipt(db, deliveries_rows(db)[0]["delivery_key"], "shown", T0 + timedelta(seconds=2))
    kept = replace(settings, message_retention_days=730)  # the default keeps everything forever
    done = store.purge(db, kept, T0 + timedelta(days=kept.message_retention_days + 1))
    assert (done["alert_deliveries"], done["alert_receipts"]) == (1, 1)
    assert store.purge(db, settings, T0 + timedelta(days=3650))["alert_deliveries"] == 0


def test_without_the_timings_table_the_alert_still_counts_as_sent(db, settings):
    """Deployed before migration 011: the timing is lost, the alert is not
    sent again every minute."""
    add(db, "s1")
    db.execute("drop table alert_receipts; drop table alert_deliveries")
    store.kv_set(db, "last_purge_at", T0.isoformat())  # the sweep is not what this is about
    s = replace(settings, alerts_enabled=True)
    payload = json.loads((Path(__file__).parent / "fixtures" / "wa_meta_inbound.json").read_text(encoding="utf-8"))
    store.insert_raw_event(db, "whatsapp", "360dialog", payload)
    at = T0 + timedelta(minutes=2, seconds=5)
    assert tick(db, s, now=at, sender=sender(db, Recorder(), at=at))["alerts"] == {"staff": 1}
    assert tick(db, s, now=at + timedelta(seconds=60), sender=sender(db, Recorder()))["alerts"] == {}
