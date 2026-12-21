"""The internal model every channel and provider is normalised into."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

WHATSAPP = "whatsapp"
INSTAGRAM = "instagram"
CHANNELS = (WHATSAPP, INSTAGRAM)

LIVE = "live"
HISTORY = "history"


@dataclass(frozen=True)
class NormalisedMessage:
    channel: str  # whatsapp | instagram
    business_id: str  # WhatsApp phone_number_id, or the Instagram account id
    customer_id: str  # WhatsApp number (digits) or BSUID; Instagram IGSID
    external_id: str  # wamid / Instagram mid — the idempotency key
    direction: str  # "in" (customer) | "out" (staff, from the app)
    sent_at: datetime  # the message's own timestamp, UTC
    msg_type: str  # text, image, audio, reaction, ...
    text: str | None  # body or caption; None for media without one
    origin: str = LIVE  # live | history
    customer_name: str | None = None  # profile name, when the payload carries it
    customer_phone: str | None = None  # WhatsApp number when the payload has it
    customer_user_id: str | None = None  # WhatsApp BSUID when the payload has it
    media_id: str | None = None
    media_mime: str | None = None
    media_url: str | None = None  # YCloud's signed download link; server-side only
    reply_to_id: str | None = None


@dataclass(frozen=True)
class ContactUpdate:
    channel: str
    customer_id: str
    display_name: str | None  # None: the contact was removed from the phone
    source: str  # "address_book" (the shop's saved name) | "profile"
    phone: str | None = None


@dataclass(frozen=True)
class AccountEvent:
    channel: str
    business_id: str
    kind: str  # e.g. PARTNER_REMOVED, HISTORY_DECLINED, HISTORY_PROGRESS
    detail: dict[str, Any]
    occurred_at: datetime | None = None
    urgent: bool = False  # tell the manager now: the watchdog may be blind


@dataclass
class NormalisedBatch:
    messages: list[NormalisedMessage] = field(default_factory=list)
    contacts: list[ContactUpdate] = field(default_factory=list)
    account_events: list[AccountEvent] = field(default_factory=list)
    ignored: int = 0  # delivery statuses and fields this system does not use

    def extend(self, other: "NormalisedBatch") -> None:
        self.messages.extend(other.messages)
        self.contacts.extend(other.contacts)
        self.account_events.extend(other.account_events)
        self.ignored += other.ignored
