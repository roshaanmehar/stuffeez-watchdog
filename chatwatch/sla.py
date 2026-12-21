"""Who gets told what, and when. The one place that decides it.

The app's "over the alert time" figures and the alerts read the same
thresholds and the same business-hours clock from here, so the screen and the
notification cannot disagree about whether a chat was missed.

Rules:

* The clock only runs while the shop is open. A wait that starts at night
  starts counting at opening time; nobody is alerted while the shop is closed.
* ``staff`` fires when a wait has been open for ``staff_seconds`` of business
  time. It then **repeats** every ``repeat_every_seconds`` (by the clock, open
  hours only) until somebody taps "On it", the customer is answered, or the
  wait goes stale. From ``loud_after_seconds`` the repeats are **loud** (long
  vibration, stays on screen, the app's alarm if it is open).
* ``manager`` fires once at ``manager_seconds``, unless somebody is on it.
* "Once" means once per wait: an alert of a level counts for the open wait when
  it was sent at or after the moment the wait started. Alerts are stored per
  conversation with their send time rather than per wait row, because a wait's
  start can move when a late webhook lands, and a moving key re-alerts.
* "On it" counts the same way: an acknowledgement made after the wait began.
* Only waits started by a live webhook alert anybody. Waits rebuilt from the
  history import are counted on the dashboard, never alerted on.
* A wait open longer than ``stale_after`` is *given up*, not *waiting*.

Dependency-free so the suite drives the real rules.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Iterable

from .business_hours import BusinessHours

STAFF = "staff"
MANAGER = "manager"
LEVELS = (STAFF, MANAGER)

# A summary sent this long after opening would describe a night that is long
# over (the clock was down all morning); skip it rather than send it late.
SUMMARY_GRACE = timedelta(hours=3)


@dataclass(frozen=True)
class Thresholds:
    staff_seconds: int = 120
    manager_seconds: int = 600
    stale_after: timedelta = timedelta(hours=72)
    repeat_every_seconds: int = 0  # 0: the staff alert does not repeat
    loud_after_seconds: int = 0  # 0: never loud

    def seconds_for(self, level: str) -> int:
        return self.staff_seconds if level == STAFF else self.manager_seconds


@dataclass(frozen=True)
class OpenWait:
    conversation_id: int
    channel: str
    customer_label: str
    started_at: datetime
    origin: str = "live"
    preview: str | None = None  # the customer's latest message, for the notification


@dataclass(frozen=True)
class SentAlert:
    conversation_id: int
    level: str
    sent_at: datetime


@dataclass(frozen=True)
class Ack:
    conversation_id: int
    acked_at: datetime


@dataclass(frozen=True)
class DueAlert:
    level: str
    wait: OpenWait
    business_waited: int
    wall_waited: int
    repeat: bool = False  # a staff alert sent again
    loud: bool = False


def wait_status(wait: OpenWait, now: datetime, thresholds: Thresholds) -> str:
    """'history' (rebuilt from the import), 'stale' (given up) or 'live'."""
    if wait.origin != "live":
        return "history"
    if now - wait.started_at > thresholds.stale_after:
        return "stale"
    return "live"


def _for_wait(wait: OpenWait, rows, attr: str):
    return [r for r in rows if r.conversation_id == wait.conversation_id and getattr(r, attr) >= wait.started_at]


def already_alerted(wait: OpenWait, level: str, sent: Iterable[SentAlert]) -> bool:
    return any(s.level == level for s in _for_wait(wait, list(sent), "sent_at"))


def acknowledged(wait: OpenWait, acks: Iterable[Ack]) -> bool:
    return bool(_for_wait(wait, list(acks), "acked_at"))


def due_alerts(
    open_waits: Iterable[OpenWait],
    sent: Iterable[SentAlert],
    now: datetime,
    hours: BusinessHours,
    thresholds: Thresholds,
    acks: Iterable[Ack] = (),
) -> list[DueAlert]:
    if not hours.is_open(now):
        return []
    sent, acks = list(sent), list(acks)
    due: list[DueAlert] = []
    for w in open_waits:
        if wait_status(w, now, thresholds) != "live" or acknowledged(w, acks):
            continue
        business_waited = hours.business_seconds(w.started_at, now)
        wall_waited = int((now - w.started_at).total_seconds())
        loud = bool(thresholds.loud_after_seconds) and business_waited >= thresholds.loud_after_seconds
        staff_sent = [s for s in _for_wait(w, sent, "sent_at") if s.level == STAFF]
        if business_waited >= thresholds.staff_seconds:
            if not staff_sent:
                due.append(DueAlert(STAFF, w, business_waited, wall_waited, loud=loud))
            elif thresholds.repeat_every_seconds:
                last = max(s.sent_at for s in staff_sent)
                if (now - last).total_seconds() >= thresholds.repeat_every_seconds:
                    due.append(DueAlert(STAFF, w, business_waited, wall_waited, repeat=True, loud=loud))
        if business_waited >= thresholds.manager_seconds and not already_alerted(w, MANAGER, sent):
            due.append(DueAlert(MANAGER, w, business_waited, wall_waited, loud=True))
    due.sort(key=lambda d: (d.level, d.wait.started_at))
    return due


def breached(business_seconds: int | None, thresholds: Thresholds) -> bool:
    """Did a wait (answered or still open) pass the staff threshold?"""
    return business_seconds is not None and business_seconds >= thresholds.staff_seconds


@dataclass(frozen=True)
class SummaryWindow:
    key: str  # dedupe key for the alerts table
    closed_from: datetime | None  # when the shop last closed (None: unknown)
    opened_at: datetime


def summary_due(now: datetime, hours: BusinessHours, sent_keys: Iterable[str]) -> SummaryWindow | None:
    """The opening-time summary that should go out now, if any: the first tick
    inside an opening interval, unless it opened more than SUMMARY_GRACE ago."""
    current = hours.current_interval(now)
    if current is None:
        return None
    opened_at = current[0]
    if now - opened_at > SUMMARY_GRACE:
        return None
    key = "summary:" + opened_at.isoformat()
    if key in set(sent_keys):
        return None
    return SummaryWindow(key=key, closed_from=hours.previous_close(now), opened_at=opened_at)


def silence_due(
    now: datetime,
    hours: BusinessHours,
    last_event_at: datetime | None,
    silence_hours: float,
    sent_keys: Iterable[str],
) -> str | None:
    """Dedupe key of a 'no webhooks for a while' alert that should go out, if any.
    A shop that is open and has heard nothing for ``silence_hours`` of opening
    time is more likely disconnected than quiet. One alert per silent stretch."""
    if silence_hours <= 0 or last_event_at is None or not hours.is_open(now):
        return None
    if hours.business_seconds(last_event_at, now) < silence_hours * 3600:
        return None
    key = "silence:" + last_event_at.isoformat()
    if key in set(sent_keys):
        return None
    return key
