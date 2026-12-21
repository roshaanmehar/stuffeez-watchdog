"""The pipeline against a real PostgreSQL: queue -> normalise -> store -> waits -> alerts."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from chatwatch import metrics, store
from chatwatch.alerts import LogSender
from chatwatch.worker import sla_tick

from .conftest import with_hours

pytestmark = pytest.mark.db

FIX = Path(__file__).parent / "fixtures"
PKT = ZoneInfo("Asia/Karachi")
T0 = datetime(2026, 12, 21, 5, 0, tzinfo=timezone.utc)  # Monday 10:00 in Lahore


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def drain(conn, settings):
    n = 0
    while store.process_next(conn, settings):
        n += 1
    return n


def push(conn, name, channel="whatsapp", provider="360dialog", body=None):
    return store.insert_raw_event(conn, channel, provider, body if body is not None else load(name))


def one(conn, sql, *params):
    return conn.execute(sql, params).fetchone()


def test_inbound_then_echo_gives_an_answered_conversation(db, settings):
    push(db, "wa_meta_inbound.json")
    push(db, "wa_meta_echo.json")
    assert drain(db, settings) == 2
    c = one(db, "select * from conversations")
    assert c["state"] == "answered" and c["customer_id"] == "923001234567" and c["customer_name"] == "Ayesha"
    w = one(db, "select * from waits")
    assert w["response_seconds"] == 180 and w["inbound_count"] == 2 and w["business_response_seconds"] == 180
    assert not w["out_of_hours"]
    assert one(db, "select count(*) as n from raw_events where status = 'done'")["n"] == 2


def test_duplicate_delivery_is_counted_once(db, settings):
    for _ in range(3):
        push(db, "wa_meta_inbound.json")
    drain(db, settings)
    assert one(db, "select count(*) as n from messages")["n"] == 2
    assert one(db, "select inbound_count from waits")["inbound_count"] == 2
    # Each repeat was absorbed, not rejected: a repeat that raised would sit in
    # the queue retrying and end as 'failed'.
    assert one(db, "select count(*) as n from raw_events where status = 'done'")["n"] == 3


def test_echo_arriving_first_gives_the_same_result(db, settings):
    push(db, "wa_meta_echo.json")
    drain(db, settings)
    assert one(db, "select state from conversations")["state"] == "idle"
    push(db, "wa_meta_inbound.json")
    drain(db, settings)
    assert one(db, "select state from conversations")["state"] == "answered"
    assert one(db, "select response_seconds from waits")["response_seconds"] == 180


def test_username_only_echo_joins_the_phone_conversation(db, settings):
    push(db, "wa_meta_inbound.json")
    echo = load("wa_meta_echo.json")
    del echo["entry"][0]["changes"][0]["value"]["message_echoes"][0]["to"]
    push(db, None, body=echo)
    drain(db, settings)
    assert one(db, "select count(*) as n from conversations")["n"] == 1
    assert one(db, "select state from conversations")["state"] == "answered"


def test_history_builds_a_baseline_and_never_pages(db, settings):
    push(db, "wa_meta_history.json")
    drain(db, settings)
    waits = db.execute("select origin, response_seconds, answered_at from waits order by started_at").fetchall()
    assert [w["origin"] for w in waits] == ["history", "history"]
    assert waits[0]["response_seconds"] == 720 and waits[1]["answered_at"] is None
    c = one(db, "select state, waiting_origin from conversations")
    assert (c["state"], c["waiting_origin"]) == ("waiting", "history")
    sender = LogSender()
    assert sla_tick(db, settings, sender, T0) == {}
    assert sender.sent == []
    base = metrics.response_stats(db, settings, T0 - timedelta(days=3650), T0, "history")
    assert base["all"]["waits"] == 2 and base["all"]["unanswered"] == 1


def test_staff_alert_repeats_turns_loud_and_escalates_once(db, settings):
    # Defaults: staff at 2m, repeat every 3m, loud from 8m, manager at 10m.
    push(db, None, body=_inbound_only())
    drain(db, settings)
    sender = LogSender()
    assert sla_tick(db, settings, sender, T0 + timedelta(minutes=1)) == {}
    assert sla_tick(db, settings, sender, T0 + timedelta(minutes=2)) == {"staff": 1}
    assert sla_tick(db, settings, sender, T0 + timedelta(minutes=3)) == {}  # 1m since the last
    assert sla_tick(db, settings, sender, T0 + timedelta(minutes=5)) == {"staff": 1}  # the repeat
    assert sla_tick(db, settings, sender, T0 + timedelta(minutes=8)) == {"staff": 1}
    assert sla_tick(db, settings, sender, T0 + timedelta(minutes=10)) == {"manager": 1}
    kinds_loud = [(b.kind, b.loud) for b in sender.sent]
    assert kinds_loud == [("staff", False), ("staff", False), ("staff", True), ("manager", True)]
    first = sender.sent[0]
    assert "Ayesha" in first.title and "4567" in first.title
    assert "923001234567" not in first.title  # masked by default
    assert first.preview.startswith("Assalam")  # the latest message, NOTIFY_WITH_TEXT on


def test_on_it_stops_repeats_and_escalation_until_a_new_question(db, settings):
    push(db, None, body=_inbound_only())
    drain(db, settings)
    sender = LogSender()
    assert sla_tick(db, settings, sender, T0 + timedelta(minutes=2)) == {"staff": 1}
    conv = one(db, "select id from conversations")["id"]
    db.execute("insert into acknowledgements (conversation_id, clerk_user_id, acked_at) values (%s, 'user_a', %s)",
               (conv, T0 + timedelta(minutes=3)))
    assert sla_tick(db, settings, sender, T0 + timedelta(minutes=6)) == {}
    assert sla_tick(db, settings, sender, T0 + timedelta(minutes=30)) == {}  # no escalation either
    push(db, "wa_meta_echo.json")  # answered at 3m...
    push(db, None, body=_inbound_only(mid="wamid.NEXT", at=T0 + timedelta(minutes=40)))  # ...then a new question
    drain(db, settings)
    assert sla_tick(db, settings, sender, T0 + timedelta(minutes=42)) == {"staff": 1}  # the old On it does not cover it


def test_repeats_off(db, settings):
    from dataclasses import replace

    s = replace(settings, repeat_every_seconds=0)
    push(db, None, body=_inbound_only())
    drain(db, s)
    sender = LogSender()
    assert sla_tick(db, s, sender, T0 + timedelta(minutes=2)) == {"staff": 1}
    assert sla_tick(db, s, sender, T0 + timedelta(minutes=9)) == {}


def test_reply_stops_alerts_and_a_new_question_starts_again(db, settings):
    push(db, None, body=_inbound_only())
    drain(db, settings)
    sender = LogSender()
    sla_tick(db, settings, sender, T0 + timedelta(minutes=2))
    push(db, "wa_meta_echo.json")  # answered at +3 min
    drain(db, settings)
    assert sla_tick(db, settings, sender, T0 + timedelta(minutes=20)) == {}
    later = _inbound_only(mid="wamid.IN-LATER", at=T0 + timedelta(minutes=30))
    push(db, None, body=later)
    drain(db, settings)
    assert sla_tick(db, settings, sender, T0 + timedelta(minutes=32)) == {"staff": 1}


def test_failed_alert_delivery_is_retried_next_tick(db, settings):
    push(db, None, body=_inbound_only())
    drain(db, settings)

    class Down:
        name = "down"

        def send(self, batch):
            raise RuntimeError("telegram unreachable")

    assert sla_tick(db, settings, Down(), T0 + timedelta(minutes=2)) == {}
    assert sla_tick(db, settings, LogSender(), T0 + timedelta(minutes=2, seconds=30)) == {"staff": 1}


def test_night_message_gets_the_opening_summary_then_alerts(db, settings):
    night = T0 - timedelta(hours=8)  # 02:00 in Lahore
    push(db, None, body=_inbound_only(at=night))
    drain(db, settings)
    assert one(db, "select out_of_hours from waits")["out_of_hours"] is True
    sender = LogSender()
    assert sla_tick(db, settings, sender, night + timedelta(hours=1)) == {}  # closed: silence
    assert sla_tick(db, settings, sender, T0 + timedelta(seconds=30)) == {"summary": 1}
    summary = sender.sent[-1]
    assert summary.kind == "summary" and len(summary.items) == 1
    assert "1 chat came in" in summary.lines[0]
    assert sla_tick(db, settings, sender, T0 + timedelta(minutes=1)) == {}
    assert sla_tick(db, settings, sender, T0 + timedelta(minutes=2)) == {"staff": 1}


def test_disconnect_alerts_the_manager_once(db, settings):
    push(db, "wa_meta_lifecycle.json")
    drain(db, settings)
    sender = LogSender()
    assert sla_tick(db, settings, sender, T0) == {"account": 2}  # PARTNER_REMOVED + history declined
    assert sla_tick(db, settings, sender, T0 + timedelta(minutes=1)) == {}
    assert any("not being detected" in line for line in sender.sent[0].lines)
    names = {r["customer_id"]: r["display_name"] for r in db.execute("select * from contacts")}
    assert names == {"923001234567": "Ayesha (Gulberg)", "923009999999": None}


def test_silence_alarm(db, settings):
    from dataclasses import replace

    s = replace(settings, silence_alert_hours=2)
    push(db, None, body=_inbound_only())
    drain(db, settings)
    db.execute("update raw_events set received_at = %s", (T0,))
    sender = LogSender()
    sla_tick(db, s, sender, T0 + timedelta(hours=2, minutes=1))
    assert "silence" in [b.kind for b in sender.sent]


def test_dismissed_wait_is_closed_and_left_out_of_response_times(db, settings):
    push(db, None, body=_inbound_only())
    drain(db, settings)
    conv = one(db, "select id from conversations")["id"]
    assert store.dismiss(db, conv, settings.hours, now=T0 + timedelta(minutes=5))
    assert not store.dismiss(db, conv, settings.hours)  # nothing waiting any more
    assert one(db, "select state from conversations")["state"] == "answered"
    stats = metrics.response_stats(db, settings, T0 - timedelta(days=1), T0 + timedelta(days=1))
    assert stats["all"]["dismissed"] == 1 and stats["all"]["answered"] == 0
    assert stats["all"]["breached_answered"] == 1  # five minutes is still five minutes


def test_metrics_and_daily_breaches(db, settings):
    push(db, "wa_meta_inbound.json")
    push(db, "wa_meta_echo.json")
    push(db, "ig_events.json", channel="instagram", provider="instagram")
    push(db, None, body=_inbound_only(mid="wamid.OPEN", customer="923005550000", at=T0 + timedelta(minutes=10)))
    drain(db, settings)
    now = T0 + timedelta(minutes=20)
    stats = metrics.response_stats(db, settings, T0 - timedelta(days=1), now)
    assert stats["whatsapp"]["answered"] == 1 and stats["instagram"]["answered"] == 1
    assert stats["all"]["median_business"] == pytest.approx(210)  # 180 s and 240 s
    rows = {(r["channel"]): r for r in metrics.daily(db, settings, now)}
    assert rows["whatsapp"]["waits"] == 2
    assert rows["whatsapp"]["breached"] == 2  # answered at 3 min, and one open for 10 min
    assert rows["instagram"]["breached"] == 1
    waiting = metrics.waiting(db, settings, now)
    assert [w.conversation_id for w in waiting] and waiting[0].breached


def test_ycloud_events_through_the_queue(db, settings):
    for event in load("wa_ycloud_events.json"):
        store.insert_raw_event(db, "whatsapp", "ycloud", event)
    drain(db, settings)
    assert one(db, "select count(*) as n from messages")["n"] == 4
    assert one(db, "select count(*) as n from conversations")["n"] == 2
    assert one(db, "select count(*) as n from account_events where urgent")["n"] == 1


def test_a_failing_event_is_retried_later_not_lost(db, settings, monkeypatch):
    push(db, "wa_meta_inbound.json")

    def boom(*a, **k):
        raise ValueError("normaliser bug")

    monkeypatch.setattr(store, "normalise", boom)
    assert store.process_next(db, settings)
    r = one(db, "select status, attempts, last_error, available_at > now() as later from raw_events")
    assert (r["status"], r["attempts"], r["later"]) == ("pending", 1, True)
    assert "normaliser bug" in r["last_error"]
    assert not store.process_next(db, settings)  # backing off, not spinning


def test_retention_clears_text_then_rows(db, settings):
    push(db, "wa_meta_history.json")
    drain(db, settings)
    from dataclasses import replace

    s = replace(settings, message_text_retention_days=30, message_retention_days=10_000)
    done = store.purge(db, s, now=T0)
    assert done["message_text"] == 3  # June's texts; the placeholder had none
    assert one(db, "select count(*) as n from messages where text is not null")["n"] == 0


def test_recompute_after_changing_hours(db, settings):
    push(db, None, body=_inbound_only(at=T0 - timedelta(minutes=30)))  # 09:30 Lahore
    drain(db, settings)
    assert one(db, "select out_of_hours from waits")["out_of_hours"] is True
    store.recompute_all(db, with_hours(settings, "mon-sun 09:00-22:00").hours)
    assert one(db, "select out_of_hours from waits")["out_of_hours"] is False


def _inbound_only(mid="wamid.IN-0001", customer="923001234567", at=T0):
    payload = load("wa_meta_inbound.json")
    value = payload["entry"][0]["changes"][0]["value"]
    m = value["messages"][0]
    m.update({"id": mid, "from": customer, "timestamp": str(int(at.timestamp()))})
    value["messages"] = [m]
    value["contacts"][0]["wa_id"] = customer
    if customer != "923001234567":
        value["contacts"][0].pop("user_id", None)
        m.pop("from_user_id", None)
    return payload
