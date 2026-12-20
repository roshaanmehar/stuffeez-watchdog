"""Sending alerts. One interface, so Firebase push or a mobile app can be added
beside Telegram without touching the SLA logic.

What leaves the server is kept to what staff need to find the chat: the
channel, the name staff saved or the customer's profile name, the last digits
of the number (unless ALERT_SHOW_FULL_NUMBER), and how long they have waited.
Never the message text.
"""

from __future__ import annotations

import html
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

import httpx

log = logging.getLogger(__name__)

STAFF = "staff"
MANAGER = "manager"
SUMMARY = "summary"
SILENCE = "silence"
ACCOUNT = "account"

# Who hears about what. Summaries go to both; problems with the connection go
# to the manager, because staff cannot fix them.
AUDIENCE = {
    STAFF: ("staff",),
    MANAGER: ("manager",),
    SUMMARY: ("staff", "manager"),
    SILENCE: ("manager",),
    ACCOUNT: ("manager",),
}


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
    """How a customer is named in an alert or on the dashboard."""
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


class AlertSender(Protocol):
    name: str

    def send(self, batch: AlertBatch) -> int:
        """Deliver the batch to its audience. Returns how many recipients got it;
        raises if none could be reached so the caller retries next tick."""


CHANNEL_ICON = {"whatsapp": "WhatsApp", "instagram": "Instagram"}


def render_text(batch: AlertBatch) -> str:
    """Telegram HTML. Everything that came from a customer is escaped."""
    out = [f"<b>{html.escape(batch.title)}</b>"]
    for line in batch.lines:
        out.append(html.escape(line))
    for item in batch.items:
        out.append(
            f"• {CHANNEL_ICON.get(item.channel, item.channel)}: {html.escape(item.label)} — "
            f"{human_duration(item.waited_seconds)}"
        )
    if batch.link:
        out.append(f'<a href="{html.escape(batch.link, quote=True)}">Open the dashboard</a>')
    return "\n".join(out)


@dataclass
class TelegramSender:
    token: str
    chats: dict[str, tuple[str, ...]]  # audience -> chat ids
    name: str = "telegram"
    client: httpx.Client = field(default_factory=lambda: httpx.Client(timeout=10))

    def send(self, batch: AlertBatch) -> int:
        chat_ids = [c for audience in AUDIENCE[batch.kind] for c in self.chats.get(audience, ())]
        chat_ids = list(dict.fromkeys(chat_ids))  # one copy each, order kept
        if not chat_ids:
            raise RuntimeError(f"no Telegram chat configured for {batch.kind} alerts")
        text = render_text(batch)
        delivered = 0
        errors = []
        for chat_id in chat_ids:
            r = self.client.post(
                f"https://api.telegram.org/bot{self.token}/sendMessage",
                json={"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True},
            )
            if r.status_code == 200 and r.json().get("ok"):
                delivered += 1
            else:
                # The token is in the URL, so never log the request; the description is safe.
                errors.append(f"chat {chat_id}: HTTP {r.status_code} {r.json().get('description', '') if r.content else ''}")
        if errors:
            log.warning("telegram delivery problems: %s", "; ".join(errors))
        if delivered == 0:
            raise RuntimeError("telegram: no chat received the alert")
        return delivered


@dataclass
class LogSender:
    """ALERTS_ENABLED=false: write what would have been sent to the log instead.
    The alert is still recorded as sent, so dry runs exercise the de-duplication."""

    name: str = "log"
    sent: list[AlertBatch] = field(default_factory=list)

    def send(self, batch: AlertBatch) -> int:
        self.sent.append(batch)
        log.info("ALERT (dry run) [%s] %s", batch.kind, render_text(batch).replace("\n", " | "))
        return 1


def make_sender(settings) -> AlertSender:
    if settings.alerts_enabled:
        if not settings.telegram_bot_token:
            raise ValueError("ALERTS_ENABLED is on but TELEGRAM_BOT_TOKEN is empty")
        return TelegramSender(
            token=settings.telegram_bot_token,
            chats={"staff": settings.telegram_staff_chat_ids, "manager": settings.telegram_manager_chat_ids},
        )
    return LogSender()


def format_window(start: datetime | None, end: datetime, tz) -> str:
    if start is None:
        return f"until {end.astimezone(tz):%H:%M}"
    s, e = start.astimezone(tz), end.astimezone(tz)
    return f"{s:%a %H:%M} → {e:%a %H:%M}"
