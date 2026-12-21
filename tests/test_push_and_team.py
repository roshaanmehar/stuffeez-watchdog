"""Web Push delivery rules, the team table, the database lockdown, packaging."""

import json
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pywebpush import WebPushException

from chatwatch import team
from chatwatch.alerts import AlertBatch, AlertItem, notification
from chatwatch.clerk_auth import frontend_api
from chatwatch.db import clean_url
from chatwatch.push import WebPushSender
from chatwatch.worker import tick

ROOT = Path(__file__).parent.parent


def add(db, who, role, status="active", subs=1):
    db.execute("insert into staff (clerk_user_id, role, status) values (%s, %s, %s)", (who, role, status))
    for i in range(subs):
        team.save_subscription(db, who, {"endpoint": f"https://push.test/{who}/{i}", "keys": {"p256dh": "k", "auth": "a"}}, "ua")


class Recorder:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail or {}

    def __call__(self, **kw):
        self.calls.append(kw)
        status = self.fail.get(kw["subscription_info"]["endpoint"])
        if status:
            raise WebPushException("nope", response=type("R", (), {"status_code": status})())


def sender(db, rec):
    return WebPushSender(db, "priv", "mailto:x@example.com", send_fn=rec)


BATCH = AlertBatch(kind="staff", title="1 chat waiting over 2m", items=(AlertItem("whatsapp", "Ayesha (••4567)", 130, 7),))


@pytest.mark.db
def test_staff_alerts_go_to_staff_and_escalations_to_managers(db):
    add(db, "s1", "staff")
    add(db, "m1", "manager")
    add(db, "p1", "staff", status="pending")
    rec = Recorder()
    assert sender(db, rec).send(BATCH) == 1
    assert rec.calls[0]["subscription_info"]["endpoint"] == "https://push.test/s1/0"
    assert rec.calls[0]["ttl"] == 600 and rec.calls[0]["headers"] == {"Urgency": "high"}
    rec = Recorder()
    sender(db, rec).send(AlertBatch(kind="manager", title="Escalation"))
    assert [c["subscription_info"]["endpoint"] for c in rec.calls] == ["https://push.test/m1/0"]


@pytest.mark.db
def test_with_no_staff_phones_the_staff_alert_reaches_a_manager(db):
    add(db, "m1", "manager")
    rec = Recorder()
    assert sender(db, rec).send(BATCH) == 1


@pytest.mark.db
def test_nobody_subscribed_raises_so_the_tick_retries(db):
    with pytest.raises(RuntimeError):
        sender(db, Recorder()).send(BATCH)


@pytest.mark.db
def test_gone_subscriptions_are_deleted_and_others_still_get_it(db):
    add(db, "s1", "staff", subs=2)
    rec = Recorder(fail={"https://push.test/s1/0": 410})
    assert sender(db, rec).send(BATCH) == 1
    assert [r["endpoint"] for r in db.execute("select endpoint from push_subscriptions")] == ["https://push.test/s1/1"]


@pytest.mark.db
def test_alerts_off_means_no_notifications(db):
    add(db, "s1", "staff")
    team.set_alerts(db, "s1", False)
    add(db, "m1", "manager")
    rec = Recorder()
    sender(db, rec).send(BATCH)
    assert [c["subscription_info"]["endpoint"] for c in rec.calls] == ["https://push.test/m1/0"]  # fell back


def test_a_chat_alert_is_one_notification_per_chat_with_its_message():
    n = notification(AlertBatch(kind="staff", title="Waiting 2m: Ayesha (••4567)",
                                items=(AlertItem("whatsapp", "Ayesha (••4567)", 130, 7),), preview="price kya hai?", loud=True))
    assert n["url"] == "/?c=7" and n["tag"] == "chatwatch-c7" and n["conversation_id"] == 7 and n["loud"] is True
    assert n["body"] == "price kya hai?\nWhatsApp, waiting 2m"
    plain = notification(AlertBatch(kind="staff", title="t", items=(AlertItem("whatsapp", "x", 130, 7),)))
    assert plain["body"] == "WhatsApp, waiting 2m"  # NOTIFY_WITH_TEXT off: no message text


def test_the_on_it_link_is_signed_for_one_chat_and_one_person():
    from chatwatch.push import ack_signature, with_ack

    note = with_ack({"conversation_id": 7, "kind": "staff"}, "user_a", "secret")
    q = dict(part.split("=") for part in note["ack_url"].split("?")[1].split("&"))
    assert q["c"] == "7" and q["u"] == "user_a"
    assert q["t"] == ack_signature("secret", 7, "user_a", int(q["e"]))
    assert q["t"] != ack_signature("secret", 8, "user_a", int(q["e"]))
    assert "ack_url" not in with_ack({"conversation_id": None, "kind": "summary"}, "user_a", "secret")


@pytest.mark.db
def test_a_tick_delivers_through_push_end_to_end(db, settings, monkeypatch):
    from dataclasses import replace

    from chatwatch import store

    add(db, "s1", "staff")
    payload = json.loads((Path(__file__).parent / "fixtures" / "wa_meta_inbound.json").read_text(encoding="utf-8"))
    store.insert_raw_event(db, "whatsapp", "360dialog", payload)
    rec = Recorder()
    s = replace(settings, alerts_enabled=True)
    now = datetime(2026, 12, 21, 5, 3, tzinfo=timezone.utc)  # 10:03 in Lahore, 3 minutes after the message
    result = tick(db, s, now=now, sender=WebPushSender(db, "priv", "mailto:x", send_fn=rec))
    assert result["retried"] == 1 and result["alerts"] == {"staff": 1}
    assert "Ayesha" in json.loads(rec.calls[0]["data"])["title"]
    assert tick(db, s, now=now + timedelta(seconds=60), sender=WebPushSender(db, "priv", "mailto:x", send_fn=rec))["alerts"] == {}  # repeat is 3m


@pytest.mark.db
def test_every_table_is_closed_to_the_supabase_data_api(db):
    rows = db.execute(
        "select c.relname, c.relrowsecurity from pg_class c join pg_namespace n on n.oid = c.relnamespace"
        " where n.nspname = 'public' and c.relkind = 'r'"
    ).fetchall()
    assert len(rows) >= 12  # not vacuous: the schema is there
    assert [r["relname"] for r in rows if not r["relrowsecurity"]] == []


def test_supabase_urls_are_cleaned_of_prisma_parameters():
    url = '"postgresql://u:p@aws-1-ap-south-1.pooler.supabase.com:6543/postgres?pgbouncer=true&sslmode=require"'
    assert clean_url(url) == "postgresql://u:p@aws-1-ap-south-1.pooler.supabase.com:6543/postgres?sslmode=require"
    assert clean_url("postgresql://u:p@h:5432/db") == "postgresql://u:p@h:5432/db"


def test_frontend_api_comes_from_the_publishable_key():
    assert frontend_api("pk_test_YnJhdmUtc2hyaW1wLTg0NDQuY2xlcmsuYWNjb3VudHMuZGV2JA") == "brave-shrimp-8444.clerk.accounts.dev"
    with pytest.raises(ValueError):
        frontend_api("not-a-key")


def test_pyproject_dependencies_match_requirements_txt():
    req = [l.strip() for l in (ROOT / "requirements.txt").read_text().splitlines() if l.strip() and not l.startswith("#")]
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    assert sorted(req) == sorted(deps)
