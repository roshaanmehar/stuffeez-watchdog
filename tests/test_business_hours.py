from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from chatwatch.business_hours import BusinessHours, HoursError

PKT = ZoneInfo("Asia/Karachi")


def pkt(y, mo, d, h=0, mi=0, s=0):
    return datetime(y, mo, d, h, mi, s, tzinfo=PKT)


# 2026-12-21 is a Monday, 2026-12-27 a Sunday.
HOURS = BusinessHours.parse("mon-sat 10:00-22:00; sun 13:00-21:00")


def test_open_and_closed():
    assert HOURS.is_open(pkt(2026, 12, 21, 10, 0))
    assert HOURS.is_open(pkt(2026, 12, 21, 21, 59, 59))
    assert not HOURS.is_open(pkt(2026, 12, 21, 22, 0))  # closing time is exclusive
    assert not HOURS.is_open(pkt(2026, 12, 21, 9, 59))
    assert not HOURS.is_open(pkt(2026, 12, 27, 12, 0))  # Sunday opens late
    assert HOURS.is_open(pkt(2026, 12, 27, 13, 0))


def test_utc_input_is_read_in_shop_time():
    # 05:00 UTC is 10:00 in Lahore.
    assert HOURS.is_open(datetime(2026, 12, 21, 5, 0, tzinfo=timezone.utc))
    assert not HOURS.is_open(datetime(2026, 12, 21, 4, 59, tzinfo=timezone.utc))


def test_business_seconds_inside_one_day():
    assert HOURS.business_seconds(pkt(2026, 12, 21, 11, 0), pkt(2026, 12, 21, 11, 2)) == 120


def test_business_seconds_skip_the_night():
    # 21:55 Monday to 10:05 Tuesday: 5 minutes before close + 5 after opening.
    assert HOURS.business_seconds(pkt(2026, 12, 21, 21, 55), pkt(2026, 12, 22, 10, 5)) == 600


def test_business_seconds_of_a_wait_started_at_night():
    assert HOURS.business_seconds(pkt(2026, 12, 22, 2, 0), pkt(2026, 12, 22, 10, 3)) == 180


def test_business_seconds_reversed_or_empty():
    assert HOURS.business_seconds(pkt(2026, 12, 21, 12), pkt(2026, 12, 21, 11)) == 0
    assert HOURS.business_seconds(pkt(2026, 12, 21, 23), pkt(2026, 12, 22, 9)) == 0


def test_past_midnight_hours():
    late = BusinessHours.parse("mon-sun 11:00-01:00")
    assert late.is_open(pkt(2026, 12, 22, 0, 30))  # Monday's hours run into Tuesday
    assert not late.is_open(pkt(2026, 12, 22, 1, 0))
    assert late.business_seconds(pkt(2026, 12, 21, 23, 0), pkt(2026, 12, 22, 12, 0)) == 3 * 3600


def test_midnight_close_written_as_24():
    h = BusinessHours.parse("mon-sun 10:00-24:00")
    assert h.is_open(pkt(2026, 12, 21, 23, 59))
    assert not h.is_open(pkt(2026, 12, 22, 0, 0))


def test_split_hours():
    h = BusinessHours.parse("fri 10:00-13:00,14:30-22:00")
    assert h.is_open(pkt(2026, 12, 25, 12, 0))
    assert not h.is_open(pkt(2026, 12, 25, 13, 30))  # Friday prayers break
    assert h.business_seconds(pkt(2026, 12, 25, 12, 59), pkt(2026, 12, 25, 14, 31)) == 120


def test_closed_dates():
    h = BusinessHours.parse("mon-sun 10:00-22:00", closed_dates="2026-12-25")
    assert not h.is_open(pkt(2026, 12, 25, 12, 0))
    assert h.is_open(pkt(2026, 12, 26, 12, 0))


def test_next_opening_and_previous_close():
    assert HOURS.next_opening(pkt(2026, 12, 21, 23, 0)) == pkt(2026, 12, 22, 10, 0)
    assert HOURS.next_opening(pkt(2026, 12, 21, 12, 0)) == pkt(2026, 12, 21, 12, 0)
    assert HOURS.next_opening(pkt(2026, 12, 26, 23, 0)) == pkt(2026, 12, 27, 13, 0)  # Saturday night -> Sunday 13:00
    assert HOURS.previous_close(pkt(2026, 12, 22, 10, 1)) == pkt(2026, 12, 21, 22, 0)
    assert HOURS.previous_close(pkt(2026, 12, 22, 3, 0)) == pkt(2026, 12, 21, 22, 0)


def test_current_interval():
    assert HOURS.current_interval(pkt(2026, 12, 21, 15)) == (pkt(2026, 12, 21, 10), pkt(2026, 12, 21, 22))
    assert HOURS.current_interval(pkt(2026, 12, 21, 23)) is None


def test_wraparound_day_range():
    h = BusinessHours.parse("sat-mon 10:00-12:00")
    assert h.is_open(pkt(2026, 12, 27, 11))  # Sunday
    assert h.is_open(pkt(2026, 12, 21, 11))  # Monday
    assert not h.is_open(pkt(2026, 12, 23, 11))  # Wednesday


@pytest.mark.parametrize("spec", ["", "funday 10:00-12:00", "mon 10-12", "mon 25:00-26:00", "mon"])
def test_bad_specs_are_refused(spec):
    with pytest.raises(HoursError):
        BusinessHours.parse(spec)


def test_long_span_is_counted_per_day():
    # One week: 6 days x 12h + Sunday 8h.
    start = pkt(2026, 12, 21, 0, 0)
    assert HOURS.business_seconds(start, start + timedelta(days=7)) == (6 * 12 + 8) * 3600
