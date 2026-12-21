"""YCloud's own webhook format (one event per POST).

Events subscribed (``enabledEvents`` on the endpoint):

* ``whatsapp.inbound_message.received`` — a customer message
  (``whatsappInboundMessage``).
* ``whatsapp.smb.message.echoes`` — a message staff sent from the WhatsApp
  Business app (``whatsappMessage``). YCloud also has
  ``whatsapp.smb.message.created`` for the same thing; it is accepted too, and
  the wamid de-duplicates if both arrive.
* ``whatsapp.smb.history`` — one history message per event, either
  ``whatsappInboundMessage`` (customer) or ``whatsappMessage`` (staff), or a
  progress-only event.
* ``whatsapp.business_account.updated`` and ``whatsapp.phone_number.quality_updated``
  — lifecycle; PARTNER_REMOVED / ACCOUNT_OFFBOARDED are urgent.
* ``whatsapp.smb.app.state.sync`` — legacy contacts sync; YCloud does not let
  new endpoints subscribe to it, but it is parsed if it ever arrives.

Direction comes from which object the event carries; times are RFC 3339; phone
numbers are E.164 with "+". ``business_id`` is the shop's number (digits), the
same key the Meta-format normaliser uses.
"""

from __future__ import annotations

from typing import Any

from ..models import HISTORY, LIVE, WHATSAPP, AccountEvent, ContactUpdate, NormalisedBatch, NormalisedMessage
from ..waits import INBOUND, OUTBOUND
from . import clip, digits, from_epoch, from_iso
from .whatsapp_meta import URGENT_ACCOUNT_WORDS, customer_key, media_link_of, media_of, msg_type_of, text_of

INBOUND_EVENTS = ("whatsapp.inbound_message.received",)
ECHO_EVENTS = ("whatsapp.smb.message.echoes", "whatsapp.smb.message.created")
HISTORY_EVENT = "whatsapp.smb.history"


def _message(m: dict[str, Any], direction: str, origin: str, business_numbers: tuple[str, ...]) -> NormalisedMessage | None:
    if direction == INBOUND:
        phone = digits(m.get("from")) or None
        user_id = m.get("fromUserId")
        business = digits(m.get("to"))
    else:
        phone = digits(m.get("to")) or None
        user_id = m.get("toUserId")
        business = digits(m.get("from"))
    business = business or (business_numbers[0] if business_numbers else "unknown")
    key = customer_key(phone, user_id)
    external_id = m.get("wamid") or m.get("id")
    sent_at = from_iso(m.get("sendTime")) or from_iso(m.get("createTime"))
    if not key or not external_id or sent_at is None:
        return None
    profile = m.get("customerProfile") or {}
    media_id, media_mime = media_of(m)
    return NormalisedMessage(
        channel=WHATSAPP,
        business_id=business,
        customer_id=key,
        external_id=str(external_id),
        direction=direction,
        sent_at=sent_at,
        msg_type=msg_type_of(m),
        text=clip(text_of(m)),
        origin=origin,
        customer_name=profile.get("name") if direction == INBOUND else None,
        customer_phone=phone,
        customer_user_id=user_id,
        media_id=media_id,
        media_mime=media_mime,
        media_url=media_link_of(m),
        reply_to_id=(m.get("context") or {}).get("id"),
    )


def normalise(payload: dict[str, Any], business_numbers: tuple[str, ...] = ()) -> NormalisedBatch:
    batch = NormalisedBatch()
    etype = str(payload.get("type") or "")

    if etype in INBOUND_EVENTS or etype in ECHO_EVENTS or etype == HISTORY_EVENT:
        origin = HISTORY if etype == HISTORY_EVENT else LIVE
        found = False
        if isinstance(payload.get("whatsappInboundMessage"), dict):
            found = True
            msg = _message(payload["whatsappInboundMessage"], INBOUND, origin, business_numbers)
            batch.messages.append(msg) if msg else None
            batch.ignored += 0 if msg else 1
        if isinstance(payload.get("whatsappMessage"), dict):
            found = True
            msg = _message(payload["whatsappMessage"], OUTBOUND, origin, business_numbers)
            batch.messages.append(msg) if msg else None
            batch.ignored += 0 if msg else 1
        # YCloud repeats phase/progress on every history message (measured on
        # the first real import, 2026-12-21: ~190 events, progress never past 5
        # although the import was complete). Only the progress-only events say
        # something about the import itself, so only they are recorded.
        if etype == HISTORY_EVENT and "progress" in payload and not found:
            batch.account_events.append(
                AccountEvent(
                    channel=WHATSAPP,
                    business_id=business_numbers[0] if business_numbers else "unknown",
                    kind="HISTORY_PROGRESS",
                    detail={"phase": payload.get("phase"), "progress": payload.get("progress")},
                    occurred_at=from_iso(payload.get("createTime")),
                )
            )
        if not found and etype != HISTORY_EVENT:
            batch.ignored += 1
        return batch

    if etype == "whatsapp.smb.app.state.sync":
        sync = payload.get("whatsappSmbAppStateSync") or {}
        for item in sync.get("stateSync") or []:
            c = item.get("contact") or {}
            phone = digits(c.get("phoneNumber")) or None
            key = customer_key(phone, c.get("userId"))
            if not key:
                batch.ignored += 1
                continue
            removed = item.get("action") == "remove"
            batch.contacts.append(
                ContactUpdate(
                    channel=WHATSAPP,
                    customer_id=key,
                    display_name=None if removed else (c.get("fullName") or c.get("firstName")),
                    source="address_book",
                    phone=phone,
                )
            )
        return batch

    if etype in ("whatsapp.business_account.updated", "whatsapp.phone_number.quality_updated"):
        obj = payload.get("whatsappBusinessAccount") or payload.get("whatsappPhoneNumber") or {}
        kind = str(obj.get("updateEvent") or etype).upper()
        batch.account_events.append(
            AccountEvent(
                channel=WHATSAPP,
                business_id=digits(obj.get("phoneNumber")) or (business_numbers[0] if business_numbers else "unknown"),
                kind=kind,
                detail={"type": etype, "updateEvent": obj.get("updateEvent")},
                occurred_at=from_iso(payload.get("createTime")) or from_epoch(None),
                urgent=any(w in kind for w in URGENT_ACCOUNT_WORDS),
            )
        )
        return batch

    batch.ignored += 1
    return batch
