"""The shop's opening hours, and time counted only while the shop is open.

Dependency-free (standard library only) so the test suite drives the real rules.

Spec format, in the shop's own timezone::

    "mon-sat 10:00-22:00; sun 13:00-21:00"
    "mon-thu 10:00-22:00; fri 10:00-13:00,14:30-22:00; sat 11:00-01:00"

A day that is not named is closed. A closing time at or before the opening time
runs past midnight into the next day ("11:00-01:00"). "24:00" closes at midnight.
Dates in ``closed_dates`` (holidays) are closed whatever the weekday says; a
closed date removes the intervals that *open* on that date.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Iterator
from zoneinfo import ZoneInfo

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class HoursError(ValueError):
    """The opening-hours spec could not be read."""


def _parse_days(token: str) -> list[int]:
    out: list[int] = []
    for part in token.lower().split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = (p.strip() for p in part.split("-", 1))
            if a not in DAYS or b not in DAYS:
                raise HoursError(f"unknown day in {part!r}")
            i = DAYS.index(a)
            while True:
                out.append(i)
                if i == DAYS.index(b):
                    break
                i = (i + 1) % 7
        else:
            if part not in DAYS:
                raise HoursError(f"unknown day {part!r}")
            out.append(DAYS.index(part))
    return out


def _parse_clock(token: str) -> tuple[time, bool]:
    """Returns (time, is_midnight_end) — "24:00" is midnight at the end of the day."""
    token = token.strip()
    try:
        hh, mm = token.split(":")
        h, m = int(hh), int(mm)
    except ValueError as exc:
        raise HoursError(f"bad time {token!r}, expected HH:MM") from exc
    if h == 24 and m == 0:
        return time(0, 0), True
    if not (0 <= h < 24 and 0 <= m < 60):
        raise HoursError(f"bad time {token!r}")
    return time(h, m), False


@dataclass(frozen=True)
class _Interval:
    opens: time
    closes: time
    closes_next_day: bool


def _parse_intervals(token: str) -> list[_Interval]:
    out = []
    for part in token.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" not in part:
            raise HoursError(f"bad interval {part!r}, expected HH:MM-HH:MM")
        a, b = part.split("-", 1)
        opens, _ = _parse_clock(a)
        closes, midnight = _parse_clock(b)
        next_day = midnight or closes <= opens
        out.append(_Interval(opens, closes, next_day))
    return out


def parse_spec(spec: str) -> dict[int, tuple[_Interval, ...]]:
    weekly: dict[int, list[_Interval]] = {}
    for clause in spec.split(";"):
        clause = clause.strip()
        if not clause:
            continue
        try:
            days, intervals = clause.split(None, 1)
        except ValueError as exc:
            raise HoursError(f"bad clause {clause!r}, expected '<days> <HH:MM-HH:MM>'") from exc
        parsed = _parse_intervals(intervals)
        for d in _parse_days(days):
            weekly.setdefault(d, []).extend(parsed)
    if not weekly:
        raise HoursError("no opening hours given")
    return {d: tuple(v) for d, v in weekly.items()}


def _parse_dates(raw: str) -> frozenset[date]:
    out = set()
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if part:
            try:
                out.add(date.fromisoformat(part))
            except ValueError as exc:
                raise HoursError(f"bad closed date {part!r}, expected YYYY-MM-DD") from exc
    return frozenset(out)


@dataclass(frozen=True)
class BusinessHours:
    tz: ZoneInfo
    weekly: dict[int, tuple[_Interval, ...]]
    closed_dates: frozenset[date] = field(default_factory=frozenset)

    @classmethod
    def parse(cls, spec: str, tz_name: str = "Asia/Karachi", closed_dates: str = "") -> "BusinessHours":
        return cls(ZoneInfo(tz_name), parse_spec(spec), _parse_dates(closed_dates))

    # -- intervals ---------------------------------------------------------

    def _intervals_opening_on(self, d: date) -> list[tuple[datetime, datetime]]:
        if d in self.closed_dates:
            return []
        out = []
        for iv in self.weekly.get(d.weekday(), ()):
            start = datetime.combine(d, iv.opens, tzinfo=self.tz)
            end_day = d + timedelta(days=1) if iv.closes_next_day else d
            end = datetime.combine(end_day, iv.closes, tzinfo=self.tz)
            out.append((start, end))
        return out

    def intervals(self, start: datetime, end: datetime) -> Iterator[tuple[datetime, datetime]]:
        """Merged opening intervals overlapping [start, end), clipped to it."""
        if end <= start:
            return
        first = start.astimezone(self.tz).date() - timedelta(days=1)
        last = end.astimezone(self.tz).date()
        raw: list[tuple[datetime, datetime]] = []
        d = first
        while d <= last:
            raw.extend(self._intervals_opening_on(d))
            d += timedelta(days=1)
        raw.sort()
        merged: list[list[datetime]] = []
        for s, e in raw:
            if merged and s <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], e)
            else:
                merged.append([s, e])
        for s, e in merged:
            if e > start and s < end:
                yield max(s, start), min(e, end)

    # -- questions ---------------------------------------------------------

    def business_seconds(self, start: datetime, end: datetime) -> int:
        """Seconds between start and end during which the shop was open."""
        return int(sum((e - s).total_seconds() for s, e in self.intervals(start, end)))

    def current_interval(self, at: datetime) -> tuple[datetime, datetime] | None:
        """The full opening interval containing ``at``, or None when closed."""
        window_start = at - timedelta(days=2)
        window_end = at + timedelta(days=2)
        for s, e in self.intervals(window_start, window_end):
            if s <= at < e:
                return s, e
        return None

    def is_open(self, at: datetime) -> bool:
        return self.current_interval(at) is not None

    def next_opening(self, at: datetime, horizon_days: int = 14) -> datetime | None:
        """``at`` itself when open, otherwise the next time the shop opens."""
        for s, e in self.intervals(at, at + timedelta(days=horizon_days)):
            return s if s > at else at
        return None

    def previous_close(self, at: datetime, horizon_days: int = 14) -> datetime | None:
        """When the shop last closed before ``at`` (ignoring the interval ``at`` is in)."""
        current = self.current_interval(at)
        before = current[0] if current else at
        last_end = None
        # Touching intervals are merged, so none of these can end exactly at the
        # start of the current one: every end seen here is a real closing time.
        for s, e in self.intervals(before - timedelta(days=horizon_days), before):
            last_end = e
        return last_end
