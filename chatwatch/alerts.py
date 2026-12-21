"""What an alert says, and the interface every way of sending one implements.

What leaves the server is kept to what staff need to find the chat: the
channel, the name staff saved or the customer's profile name, the last digits
of the number (unless ALERT_SHOW_FULL_NUMBER), and how long they have waited.
Never the message text. A push notification passes through the browser
vendor's push service (Google, Apple, Mozilla), so this matters.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

log = logging.getLogger(__name__)

STAFF = "staff"
MANAGER = "manager"
SUMMARY = "summary"
SILENCE = "silence"
ACCOUNT = "account"

# Which staff roles hear about what. Connection problems go to managers,
# because the floor staff cannot fix them.
AUDIENCE = {
    STAFF: ("staff",),
    MANAGER: ("manager",),
    SUMMARY: ("staff", "manager"),
    SILENCE: ("manager",),
    ACCOUNT: ("manager",),
}

# How long a push service should keep trying to deliver: a 2-minute alert that
# arrives an hour late is noise, a disconnect notice is not.
TTL_SECONDS = {STAFF: 600, MANAGER: 1800, SUMMARY: 3 * 3600, SILENCE: 6 * 3600, ACCOUNT: 24 * 3600}

CHANNEL_NAME = {"whatsapp": "WhatsApp", "instagram": "Instagram"}


def mask_number(number: str | None, show_full: bool = False) -> str:
    if not number:
        return ""
    if show_full:
        return "+" + number
    return "••" + number[-4:]


def customer_label(
    channel: str,
    customer_id: str,
    saved_name: str | None = None,
    profile_name: str | None = None,
    phone: str | None = None,
    show_full_number: bool = False,
) -> str:
    """How a customer is named in an alert or in the app."""
    name = saved_name or profile_name
    if channel == "instagram":
        if name:
            return name if name.startswith("@") or " " in name else "@" + name
        return "Instagram user …" + customer_id[-4:]
    number = mask_number(phone or (customer_id if customer_id.isdigit() else None), show_full_number)
    if name and number:
        return f"{name} ({number})"
    return name or number or "WhatsApp user …" + customer_id[-4:]


def human_duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}m"
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours}h {minutes:02d}m"
    return f"{hours // 24}d {hours % 24}h"


@dataclass(frozen=True)
class AlertItem:
    channel: str
    label: str
    waited_seconds: int  # business-hours seconds
    conversation_id: int | None = None


@dataclass(frozen=True)
class AlertBatch:
    kind: str  # STAFF | MANAGER | SUMMARY | SILENCE | ACCOUNT
    title: str
    items: tuple[AlertItem, ...] = ()
    lines: tuple[str, ...] = ()  # free text lines (summary figures, account detail)
    link: str = ""
    loud: bool = False  # vibrate long, stay on screen, sound the app's alarm
    preview: str | None = None  # the customer's latest message (NOTIFY_WITH_TEXT)


class AlertSender(Protocol):
    name: str

    def send(self, batch: AlertBatch) -> int:
        """Deliver the batch to its audience. Returns how many devices got it;
        raises if none could be reached, so the caller retries next tick."""


def render_text(batch: AlertBatch) -> str:
    """Plain text: the notification body and the dry-run log line."""
    out = list(batch.lines)
    for item in batch.items:
        out.append(f"{item.label} on {CHANNEL_NAME.get(item.channel, item.channel)}: {human_duration(item.waited_seconds)}")
    return "\n".join(out)


def notification(batch: AlertBatch) -> dict:
    """The JSON the service worker turns into a notification. A staff or manager
    alert is about one chat: its tag is that chat's, so a repeat replaces the
    last one instead of piling up, and tapping it opens that chat."""
    single = batch.items[0].conversation_id if len(batch.items) == 1 else None
    if single and batch.kind in (STAFF, MANAGER):
        item = batch.items[0]
        where = f"{CHANNEL_NAME.get(item.channel, item.channel)}, waiting {human_duration(item.waited_seconds)}"
        text = (batch.preview or "").strip()
        if len(text) > 140:
            text = text[:139] + "…"
        body = f"{text}\n{where}" if text else where
        tag = f"chatwatch-c{single}"
    else:
        body = render_text(batch)
        tag = f"chatwatch-{batch.kind}"
    return {
        "title": batch.title,
        "body": body,
        "tag": tag,
        "url": f"/?c={single}" if single else "/",
        "kind": batch.kind,
        "loud": batch.loud,
        "conversation_id": single,
    }


@dataclass
class LogSender:
    """ALERTS_ENABLED=false: write what would have been sent to the log instead.
    The alert is still recorded as sent, so dry runs exercise the de-duplication."""

    name: str = "log"
    sent: list[AlertBatch] = field(default_factory=list)

    def send(self, batch: AlertBatch) -> int:
        self.sent.append(batch)
        log.info("ALERT (dry run) [%s] %s | %s", batch.kind, batch.title, render_text(batch).replace("\n", " | "))
        return 1


def format_window(start: datetime | None, end: datetime, tz) -> str:
    if start is None:
        return f"until {end.astimezone(tz):%H:%M}"
    s, e = start.astimezone(tz), end.astimezone(tz)
    return f"{s:%a %H:%M} to {e:%a %H:%M}"
