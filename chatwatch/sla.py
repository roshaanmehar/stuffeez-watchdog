"""Who gets told what, and when. The one place that decides it.

The dashboard's "over threshold" figures and the alerts read the same
thresholds and the same business-hours clock from here, so the screen and the
Telegram message cannot disagree about whether a chat was missed.

Rules:

* The clock only runs while the shop is open. A wait that starts at night
  starts counting at opening time; nobody is paged while the shop is closed.
* ``staff`` fires when a wait has been open for ``staff_seconds`` of business
  time, ``manager`` at ``manager_seconds``. Both can fire on the same tick
  (e.g. after the worker was down) — each is still sent once.
* "Once" means once per wait: an alert of a level counts for the open wait when
  it was sent at or after the moment the wait started. Alerts are stored per
  conversation with their send time rather than per wait row, because a wait's
  start can move when a late webhook lands, and a moving key re-alerts.
* Only waits started by a live webhook page anybody. Waits rebuilt from the
  history import are counted on the dashboard, never paged.
* A wait open longer than ``stale_after`` is *given up*, not *waiting*: it is
  listed and counted, not paged again.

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
# over (the worker was down all morning); skip it rather than send it late.
SUMMARY_GRACE = timedelta(hours=3)


@dataclass(frozen=True)
class Thresholds:
    staff_seconds: int = 120
    manager_seconds: int = 600
    stale_after: timedelta = timedelta(hours=72)

    def seconds_for(self, level: str) -> int:
        return self.staff_seconds if level == STAFF else self.manager_seconds


@dataclass(frozen=True)
class OpenWait:
    conversation_id: int
    channel: str
    customer_label: str
    started_at: datetime
    origin: str = "live"


@dataclass(frozen=True)
class SentAlert:
    conversation_id: int
    level: str
    sent_at: datetime


@dataclass(frozen=True)
class DueAlert:
    level: str
    wait: OpenWait
    business_waited: int
    wall_waited: int


def wait_status(wait: OpenWait, now: datetime, thresholds: Thresholds) -> str:
    """'history' (rebuilt from the import), 'stale' (given up) or 'live'."""
    if wait.origin != "live":
        return "history"
    if now - wait.started_at > thresholds.stale_after:
        return "stale"
    return "live"


def already_alerted(wait: OpenWait, level: str, sent: Iterable[SentAlert]) -> bool:
    return any(
        s.conversation_id == wait.conversation_id and s.level == level and s.sent_at >= wait.started_at
        for s in sent
    )


def due_alerts(
    open_waits: Iterable[OpenWait],
    sent: Iterable[SentAlert],
    now: datetime,
    hours: BusinessHours,
    thresholds: Thresholds,
) -> list[DueAlert]:
    if not hours.is_open(now):
        return []
    sent = list(sent)
    due: list[DueAlert] = []
    for w in open_waits:
        if wait_status(w, now, thresholds) != "live":
            continue
        business_waited = hours.business_seconds(w.started_at, now)
        wall_waited = int((now - w.started_at).total_seconds())
        for level in LEVELS:
            if business_waited >= thresholds.seconds_for(level) and not already_alerted(w, level, sent):
                due.append(DueAlert(level, w, business_waited, wall_waited))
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
    """The opening-time summary that should go out now, if any.

    One per opening: the first tick inside an opening interval sends a summary
    of what came in while the shop was closed, unless the interval opened more
    than SUMMARY_GRACE ago.
    """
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

    A shop that is open and has heard nothing from either inbox for
    ``silence_hours`` of opening time is more likely disconnected than quiet:
    the most common cause is somebody pressing Disconnect in the WhatsApp
    Business app. One alert per silent stretch.
    """
    if silence_hours <= 0 or last_event_at is None or not hours.is_open(now):
        return None
    if hours.business_seconds(last_event_at, now) < silence_hours * 3600:
        return None
    key = "silence:" + last_event_at.isoformat()
    if key in set(sent_keys):
        return None
    return key
