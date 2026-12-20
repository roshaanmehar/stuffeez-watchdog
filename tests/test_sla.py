from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from chatwatch.business_hours import BusinessHours
from chatwatch.sla import (
    MANAGER,
    STAFF,
    OpenWait,
    SentAlert,
    Thresholds,
    breached,
    due_alerts,
    silence_due,
    summary_due,
    wait_status,
)

PKT = ZoneInfo("Asia/Karachi")
HOURS = BusinessHours.parse("mon-sat 10:00-22:00; sun 13:00-21:00")
TH = Thresholds(staff_seconds=120, manager_seconds=600, stale_after=timedelta(hours=72))


def pkt(d, h, mi=0, s=0):
    return datetime(2026, 12, d, h, mi, s, tzinfo=PKT)


def wait(started, cid=1, origin="live"):
    return OpenWait(cid, "whatsapp", "Ali ••4567", started, origin)


def levels(due):
    return [d.level for d in due]


def test_nothing_due_before_threshold():
    assert due_alerts([wait(pkt(21, 12, 0))], [], pkt(21, 12, 1, 59), HOURS, TH) == []


def test_staff_alert_at_two_minutes():
    due = due_alerts([wait(pkt(21, 12, 0))], [], pkt(21, 12, 2), HOURS, TH)
    assert levels(due) == [STAFF]
    assert due[0].business_waited == 120


def test_manager_escalation_at_ten_minutes_after_staff_was_told():
    w = wait(pkt(21, 12, 0))
    sent = [SentAlert(1, STAFF, pkt(21, 12, 2))]
    assert levels(due_alerts([w], sent, pkt(21, 12, 9), HOURS, TH)) == []
    assert levels(due_alerts([w], sent, pkt(21, 12, 10), HOURS, TH)) == [MANAGER]


def test_both_levels_due_at_once_are_both_sent():
    assert levels(due_alerts([wait(pkt(21, 12, 0))], [], pkt(21, 12, 30), HOURS, TH)) == [MANAGER, STAFF]


def test_no_duplicate_alert_for_the_same_wait():
    w = wait(pkt(21, 12, 0))
    sent = [SentAlert(1, STAFF, pkt(21, 12, 2)), SentAlert(1, MANAGER, pkt(21, 12, 10))]
    assert due_alerts([w], sent, pkt(21, 15, 0), HOURS, TH) == []


def test_alert_for_an_earlier_wait_does_not_count_for_a_new_one():
    sent = [SentAlert(1, STAFF, pkt(21, 11, 2))]  # about the 11:00 wait
    assert levels(due_alerts([wait(pkt(21, 12, 0))], sent, pkt(21, 12, 3), HOURS, TH)) == [STAFF]


def test_wait_start_moving_earlier_does_not_realert():
    # Alert sent at 12:03 for a wait thought to start at 12:01; a late webhook
    # shows the first message was at 12:00. Still the same wait: no new alert.
    sent = [SentAlert(1, STAFF, pkt(21, 12, 3))]
    assert levels(due_alerts([wait(pkt(21, 12, 0))], sent, pkt(21, 12, 4), HOURS, TH)) == []


def test_other_conversations_alerts_do_not_count():
    sent = [SentAlert(2, STAFF, pkt(21, 12, 2))]
    assert levels(due_alerts([wait(pkt(21, 12, 0), cid=1)], sent, pkt(21, 12, 3), HOURS, TH)) == [STAFF]


def test_nobody_is_paged_while_closed():
    assert due_alerts([wait(pkt(21, 21, 0))], [], pkt(21, 23, 0), HOURS, TH) == []


def test_night_message_starts_counting_at_opening():
    w = wait(pkt(22, 2, 0))
    assert due_alerts([w], [], pkt(22, 10, 1), HOURS, TH) == []
    assert levels(due_alerts([w], [], pkt(22, 10, 2), HOURS, TH)) == [STAFF]


def test_message_just_before_close_carries_over_to_morning():
    w = wait(pkt(21, 21, 59))  # one business minute before closing
    assert due_alerts([w], [], pkt(22, 10, 0, 30), HOURS, TH) == []
    assert levels(due_alerts([w], [], pkt(22, 10, 1), HOURS, TH)) == [STAFF]


def test_history_waits_are_never_paged():
    assert due_alerts([wait(pkt(21, 12, 0), origin="history")], [], pkt(21, 13), HOURS, TH) == []


def test_stale_waits_are_given_up_not_paged():
    w = wait(pkt(17, 12, 0))
    now = pkt(21, 12, 0)
    assert wait_status(w, now, TH) == "stale"
    assert due_alerts([w], [], now, HOURS, TH) == []


def test_breached():
    assert breached(120, TH) and breached(4000, TH)
    assert not breached(119, TH) and not breached(None, TH)


# -- opening summary -------------------------------------------------------


def test_summary_due_once_after_opening():
    s = summary_due(pkt(22, 10, 0, 30), HOURS, [])
    assert s is not None
    assert s.opened_at == pkt(22, 10, 0)
    assert s.closed_from == pkt(21, 22, 0)
    assert summary_due(pkt(22, 10, 1), HOURS, [s.key]) is None


def test_no_summary_while_closed_or_long_after_opening():
    assert summary_due(pkt(22, 3, 0), HOURS, []) is None
    assert summary_due(pkt(22, 14, 0), HOURS, []) is None


# -- silence ---------------------------------------------------------------


def test_silence_alert_after_hours_of_open_time_without_events():
    last = pkt(21, 12, 0)
    assert silence_due(pkt(21, 14, 59), HOURS, last, 3, []) is None
    key = silence_due(pkt(21, 15, 0), HOURS, last, 3, [])
    assert key is not None
    assert silence_due(pkt(21, 16, 0), HOURS, last, 3, [key]) is None


def test_a_quiet_night_is_not_silence():
    # Last event at 21:30; by 10:30 next morning only 1.5 open hours have passed.
    assert silence_due(pkt(22, 10, 30), HOURS, pkt(21, 21, 30), 3, []) is None


def test_silence_disabled():
    assert silence_due(pkt(21, 20, 0), HOURS, pkt(21, 10, 0), 0, []) is None
