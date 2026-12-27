"""Texnity's webhook format (one event per POST), measured on the live
endpoint on 2026-12-27 (docs/TEXNITY.md, "Webhooks").

* ``message.received`` — a customer message. ``contact`` has the customer's
  ``name`` and ``number`` (digits, with the country code); ``message`` has
  Texnity's own ``id``, Meta's wamid as ``message_id``, ``content`` (the text
  or caption), ``attachments`` (one object, or null), ``location``,
  ``reply_to_id``, ``created_at`` (ISO 8601 with an offset) and
  ``sender_type: "contact"``.
* ``message.sent`` — a message the shop sent, same shape. ``sender_type`` is
  ``"agent"`` for a person (seen for pictures sent from the phone). Any other
  sender type is an automated message (Texnity's order confirmations and
  flows): it is kept and shown, but it neither answers a customer nor counts
  as staff stepping in (``AUTOMATED``, waits.NON_WAITING_TYPES).
* ``message.status_updated`` and ``message.failed`` — receipts, not used yet.

The customer key is the number, the same key the other WhatsApp normalisers
use, so a chat keeps one conversation whichever provider carried it.
"""

from __future__ import annotations

from datetime import timezone
from typing import Any

from ..models import LIVE, WHATSAPP, NormalisedBatch, NormalisedMessage
from ..waits import INBOUND, OUTBOUND
from . import clip, digits, from_iso

RECEIVED = "message.received"
SENT = "message.sent"
RECEIPTS = ("message.status_updated", "message.failed")
EVENTS = (RECEIVED, SENT, *RECEIPTS)

# Sender types that are a person at the shop. Anything else on message.sent is
# a machine (order confirmations, flows, campaigns).
STAFF_SENDERS = frozenset({"agent", "user", "staff", "human", "admin"})
AUTOMATED = "automated"


def _msg_type(message: dict[str, Any]) -> str:
    att = message.get("attachments")
    if isinstance(att, list):
        att = att[0] if att else None
    if isinstance(att, dict):
        mime = str(att.get("type") or att.get("mime_type") or "").lower()
        for prefix, kind in (("image/webp", "sticker"), ("image/", "image"), ("audio/", "audio"), ("video/", "video")):
            if mime.startswith(prefix):
                return kind
        return "document"
    if message.get("location"):
        return "location"
    return "text"


def _attachment(message: dict[str, Any]) -> dict[str, Any]:
    att = message.get("attachments")
    if isinstance(att, list):
        att = att[0] if att else None
    return att if isinstance(att, dict) else {}


def normalise(payload: dict[str, Any], business_numbers: tuple[str, ...] = ()) -> NormalisedBatch:
    batch = NormalisedBatch()
    event = str(payload.get("event") or "")
    if event not in (RECEIVED, SENT):
        batch.ignored += 1  # receipts and anything Texnity adds later
        return batch
    message = payload.get("message")
    contact = payload.get("contact") or {}
    if not isinstance(message, dict) or not isinstance(contact, dict):
        batch.ignored += 1
        return batch
    phone = digits(contact.get("number")) or None
    external_id = message.get("message_id") or (f"texnity:{message['id']}" if message.get("id") else None)
    sent_at = from_iso(message.get("created_at"))
    sent_at = sent_at.astimezone(timezone.utc) if sent_at else None  # Texnity stamps Pakistan time
    if not phone or not external_id or sent_at is None:
        batch.ignored += 1
        return batch

    direction = INBOUND if event == RECEIVED else OUTBOUND
    sender = str(message.get("sender_type") or "").lower()
    msg_type = _msg_type(message)
    if direction == OUTBOUND and sender not in STAFF_SENDERS:
        msg_type = AUTOMATED
    att = _attachment(message)
    business = business_numbers[0] if business_numbers else f"texnity:{payload.get('instance_id') or 'unknown'}"
    reply_to = message.get("reply_to_id")
    batch.messages.append(
        NormalisedMessage(
            channel=WHATSAPP,
            business_id=business,
            customer_id=phone,
            external_id=str(external_id),
            direction=direction,
            sent_at=sent_at,
            msg_type=msg_type,
            text=clip(message.get("content")),
            origin=LIVE,
            customer_name=contact.get("name") or None,  # the customer's, on both events
            customer_phone=phone,
            media_id=str(att["media_id"]) if att.get("media_id") else None,
            media_mime=att.get("mime_type") or att.get("type") or None,
            media_url=att.get("url") or None,
            reply_to_id=str(reply_to) if reply_to else None,
        )
    )
    return batch
