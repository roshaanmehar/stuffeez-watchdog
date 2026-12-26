"""The 10-second clock: when the next alert is due (it must agree with
sla.due_alerts), keeping that time written down, the database's check, the
alerts-only endpoint, and sending to every phone at once."""

import json
import random
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from chatwatch import fastclock, sla, store, team, web
from chatwatch.business_hours import BusinessHours
from chatwatch.config import Settings
from chatwatch.push import WebPushSender
from chatwatch.worker import tick

HOURS = BusinessHours.parse("mon-sat 10:00-22:00; sun 12:00-18:00", "Asia/Karachi", "2026-12-25")
TH = sla.Thresholds(staff_seconds=120, manager_seconds=600, stale_after=timedelta(hours=72),
                    repeat_every_seconds=180, loud_after_seconds=480)
T0 = datetime(2026, 12, 21, 5, 0, tzinfo=timezone.utc)  # Monday 10:00 in Lahore
S = timedelta(seconds=1)


def pkt(day, h, m=0, s=0):
    return datetime(2026, 12, day, h, m, s, tzinfo=timezone(timedelta(hours=5)))


# -- when ---------------------------------------------------------------------------------------------


def test_when_open_for_counts_only_opening_time():
    assert fastclock.when_open_for(HOURS, pkt(21, 10), 120) == pkt(21, 10, 2)
    assert fastclock.when_open_for(HOURS, pkt(21, 8, 30), 120) == pkt(21, 10, 2)  # closed: counts from opening
    assert fastclock.when_open_for(HOURS, pkt(21, 21, 59), 120) == pkt(22, 10, 1)  # past closing: next morning
    assert fastclock.when_open_for(HOURS, pkt(21, 21, 58), 120) == pkt(22, 10, 0)  # exactly at closing: opening
    assert fastclock.when_open_for(HOURS, pkt(24, 21, 59), 120) == pkt(26, 10, 1)  # the 25th is a holiday
    assert fastclock.when_open_for(HOURS, pkt(26, 21, 59), 120) == pkt(27, 12, 1)  # Sunday opens at noon


def test_next_due_agrees_with_due_alerts_on_random_waits():
    """Whatever next_due says, due_alerts sends nothing a second before and
    something at that moment. Checked on waits that start at any hour, with
    and without earlier alerts and an On it."""
    rng = random.Random(7)
    checked = 0
    for _ in range(400):
        start = pkt(21, 0) + timedelta(seconds=rng.randrange(0, 7 * 86400))
        w = sla.OpenWait(1, "whatsapp", "x", start)
        sent, acks = [], []
        if rng.random() < 0.5:  # a staff alert already went
            first = fastclock.when_open_for(HOURS, start, TH.staff_seconds)
            sent.append(sla.SentAlert(1, "staff", first + timedelta(seconds=rng.randrange(0, 50))))
        if rng.random() < 0.15:
            acks.append(sla.Ack(1, start + timedelta(seconds=rng.randrange(1, 900))))
        now = max([start] + [s.sent_at for s in sent]) + S
        if sla.due_alerts([w], sent, now, HOURS, TH, acks):
            continue  # already due: not what this checks
        t = fastclock.next_due([w], sent, now, HOURS, TH, acks)
        if t is None:
            assert acks and acks[0].acked_at <= now or not sla.due_alerts([w], sent, now + timedelta(days=4), HOURS, TH, acks)
            continue
        assert sla.due_alerts([w], sent, t, HOURS, TH, acks), (start, sent, t)
        assert not sla.due_alerts([w], sent, t - S, HOURS, TH, acks), (start, sent, t)
        middle = now + (t - now) * rng.random()
        assert not sla.due_alerts([w], sent, middle, HOURS, TH, acks)
        checked += 1
    assert checked > 200  # not vacuous


def test_next_due_ignores_history_stale_and_acknowledged_waits():
    live = sla.OpenWait(1, "whatsapp", "x", pkt(21, 10))
    assert fastclock.next_due([replace(live, origin="history")], [], pkt(21, 10), HOURS, TH) is None
    assert fastclock.next_due([live], [], pkt(21, 10), HOURS, TH, [sla.Ack(1, pkt(21, 10, 1))]) is None
    old = replace(live, started_at=pkt(21, 21, 59))
    assert fastclock.next_due([old], [], pkt(21, 22), HOURS, replace(TH, stale_after=timedelta(hours=1))) is None
    # After the first staff alert: the repeat, 3 minutes on, comes before the escalation.
    sent = [sla.SentAlert(1, "staff", pkt(21, 10, 2))]
    assert fastclock.next_due([live], sent, pkt(21, 10, 2), HOURS, TH) == pkt(21, 10, 5)
    # Right after a send, a time already past (a send that failed) is the minute tick's to retry.
    assert fastclock.next_due([live], [], pkt(21, 10, 3), HOURS, TH, after=pkt(21, 10, 3)) == pkt(21, 10, 10)


# -- keeping the time written down --------------------------------------------------------------------------


def inbound(db):
    payload = json.loads((Path(__file__).parent / "fixtures" / "wa_meta_inbound.json").read_text(encoding="utf-8"))
    store.insert_raw_event(db, "whatsapp", "360dialog", payload)


def clock(db):
    return db.execute("select due_at, poked_at from alert_clock").fetchone()


@pytest.mark.db
def test_a_new_wait_sets_the_clock_and_each_send_moves_it_on(db, settings):
    assert clock(db)["due_at"] is None
    inbound(db)  # the fixture's message is at 10:00 in Lahore
    assert store.process_next(db, settings)
    assert clock(db)["due_at"] == T0 + timedelta(minutes=2)  # set as the message was stored

    at = T0 + timedelta(minutes=2, seconds=3)
    assert tick(db, settings, now=at)["alerts"] == {"staff": 1}
    assert clock(db)["due_at"] == at + timedelta(minutes=3)  # the repeat

    conv = db.execute("select id from conversations").fetchone()["id"]
    db.execute("insert into acknowledgements (conversation_id, clerk_user_id, acked_at) values (%s, 'user_boss', %s)",
               (conv, at + timedelta(seconds=30)))
    tick(db, settings, now=at + timedelta(seconds=40))
    assert clock(db)["due_at"] is None  # somebody is on it: nothing more is due


@pytest.mark.db
def test_a_message_only_ever_moves_the_clock_earlier(db, settings):
    db.execute("update alert_clock set due_at = %s", (T0 + timedelta(minutes=1),))
    inbound(db)
    store.process_next(db, settings)
    assert clock(db)["due_at"] == T0 + timedelta(minutes=1)


@pytest.mark.db
def test_a_send_that_fails_leaves_the_retry_to_the_minute_tick(db, settings):
    inbound(db)
    store.process_next(db, settings)
    at = T0 + timedelta(minutes=2, seconds=3)
    nobody = WebPushSender(db, "priv", "mailto:x", send_fn=lambda **kw: None)  # nobody has alerts on
    assert tick(db, replace(settings, alerts_enabled=True), now=at, sender=nobody)["alerts"] == {}
    assert clock(db)["due_at"] == T0 + timedelta(minutes=10)  # the escalation, not "now" over and over


# -- the database's check ---------------------------------------------------------------------------------


@pytest.mark.db
def test_the_database_asks_once_per_due_time_and_again_only_after_30_seconds(db):
    due = lambda: db.execute("select chatwatch_alert_due() as d").fetchone()["d"]  # noqa: E731
    assert due() is False  # nothing due
    db.execute("update alert_clock set due_at = now() + interval '1 minute'")
    assert due() is False
    db.execute("update alert_clock set due_at = now() - interval '1 second'")
    assert due() is True
    db.execute("update alert_clock set poked_at = now()")
    assert due() is False  # asked already
    db.execute("update alert_clock set due_at = now() - interval '1 second', poked_at = now() - interval '5 seconds'")
    assert due() is True  # a newer due time than the last ask
    db.execute("update alert_clock set due_at = now() - interval '40 seconds', poked_at = now() - interval '31 seconds'")
    assert due() is True  # the time did not move: the call failed, ask again


@pytest.mark.db
def test_without_vault_and_pg_net_the_check_does_nothing(db):
    db.execute("update alert_clock set due_at = now() - interval '1 second'")
    db.execute("select chatwatch_poke_alerts()")
    assert clock(db)["poked_at"] is None


@pytest.mark.db
def test_the_check_is_not_callable_through_the_data_api(db):
    rows = db.execute(
        "select p.proname, has_function_privilege('public', p.oid, 'execute') as anyone from pg_proc p"
        " where p.proname in ('chatwatch_alert_due', 'chatwatch_poke_alerts')"
    ).fetchall()
    assert len(rows) == 2 and not any(r["anyone"] for r in rows)


# -- the alerts-only endpoint ---------------------------------------------------------------------------------


@pytest.fixture
def client(db, env):
    env.setenv("ALERTS_POKE_SECRET", "poke-secret")
    web.SETTINGS = Settings.from_env()
    with TestClient(web.app) as c:
        yield c


@pytest.mark.db
def test_the_alerts_endpoint_runs_only_the_alerts_with_its_own_secret(client, db, monkeypatch):
    from chatwatch import instagram_api

    monkeypatch.setattr(instagram_api, "poll_conversations", lambda *a, **k: pytest.fail("not the alert clock's job"))
    assert client.post("/api/cron/alerts").status_code == 401
    assert client.post("/api/cron/alerts", headers={"Authorization": "Bearer cron-secret"}).status_code == 401
    r = client.post("/api/cron/alerts", headers={"Authorization": "Bearer poke-secret"})
    assert r.status_code == 200 and r.json() == {"alerts": {}, "next_due": None}
    assert store.kv_get(db, fastclock.LAST_RUN_KEY) is not None
    assert db.execute("select count(*) as n from worker_heartbeat").fetchone()["n"] == 0  # the minute tick's, untouched


@pytest.mark.db
def test_with_no_secret_set_the_endpoint_stays_shut(client, env):
    env.setenv("ALERTS_POKE_SECRET", "")
    web.SETTINGS = Settings.from_env()
    assert client.post("/api/cron/alerts", headers={"Authorization": "Bearer "}).status_code == 401


# -- every phone at once ------------------------------------------------------------------------------------


@pytest.mark.db
def test_phones_are_sent_to_at_once(db):
    db.execute("insert into staff (clerk_user_id, role, status) values ('s1', 'staff', 'active')")
    for i in range(4):
        team.save_subscription(db, "s1", {"endpoint": f"https://push.test/s1/{i}", "keys": {"p256dh": "k", "auth": "a"}}, "ua")

    def slow(**kw):
        time.sleep(0.5)

    started = time.monotonic()
    from chatwatch.alerts import AlertBatch

    n = WebPushSender(db, "priv", "mailto:x", send_fn=slow, ack_secret="s").send(AlertBatch(kind="staff", title="t"))
    took = time.monotonic() - started
    assert n == 4 and took < 1.5, took  # one after another would take 2 seconds
    assert db.execute("select count(*) as n from push_subscriptions where last_success_at is not null").fetchone()["n"] == 4
    assert db.execute("select count(*) as n from alert_deliveries").fetchone()["n"] == 4


@pytest.mark.db
def test_without_the_clock_table_the_minute_tick_still_runs(db, settings):
    inbound(db)
    db.execute("drop table alert_clock")
    assert store.process_next(db, settings)  # the message is stored all the same
    result = tick(db, settings, now=T0 + timedelta(minutes=2, seconds=3))
    assert result["alerts"] == {"staff": 1}
    assert db.execute("select count(*) as n from worker_heartbeat").fetchone()["n"] == 1
