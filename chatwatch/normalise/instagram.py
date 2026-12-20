"""Instagram API with Instagram Login — webhook format.

``object`` is "instagram"; ``entry[].id`` is the shop's Instagram professional
account id; each ``messaging[]`` item has ``sender``, ``recipient``,
``timestamp`` (milliseconds) and one of ``message``, ``reaction``, ``read``,
``postback``, ``referral``, ``message_edit``.

* A message with ``is_echo: true`` was sent by the shop (from the Instagram app
  or any tool): sender is the shop, recipient the customer. That is the
  "answered" signal.
* ``is_self`` messages are the account messaging itself (Meta's set-up test):
  ignored.
* ``is_deleted`` is an unsend: recorded as type "deleted", which opens nothing.
* ``postback`` (an ice-breaker or button tap) is a customer message.
* ``read`` (messaging_seen), ``referral`` and ``message_edit`` are counted as
  ignored: none of them is a question or an answer.

The customer is whichever side is not the shop.
"""

from __future__ import annotations

from typing import Any

from ..models import INSTAGRAM, LIVE, NormalisedBatch, NormalisedMessage
from ..waits import INBOUND, OUTBOUND
from . import clip, from_epoch


def _message_type(message: dict[str, Any]) -> str:
    if message.get("is_deleted"):
        return "deleted"
    if message.get("is_unsupported"):
        return "unsupported"
    attachments = message.get("attachments") or []
    if attachments:
        return str(attachments[0].get("type") or "attachment").lower()
    if message.get("text") is not None:
        return "text"
    return "unknown"


def normalise(payload: dict[str, Any]) -> NormalisedBatch:
    batch = NormalisedBatch()
    if payload.get("object") not in (None, "instagram"):
        batch.ignored += 1
        return batch
    for entry in payload.get("entry") or []:
        business = str(entry.get("id") or "")
        for item in entry.get("messaging") or []:
            msg = _item(item, business)
            if msg is None:
                batch.ignored += 1
            else:
                batch.messages.append(msg)
        # Comment/mention webhooks use `changes`, not `messaging`.
        batch.ignored += len(entry.get("changes") or [])
    return batch


def _item(item: dict[str, Any], business: str) -> NormalisedMessage | None:
    sender = str((item.get("sender") or {}).get("id") or "")
    recipient = str((item.get("recipient") or {}).get("id") or "")
    sent_at = from_epoch(item.get("timestamp"), millis=True)
    if not sender or not recipient or sent_at is None:
        return None

    if isinstance(item.get("message"), dict):
        message = item["message"]
        if message.get("is_self"):
            return None
        echo = bool(message.get("is_echo")) or sender == business
        mid = message.get("mid")
        if not mid:
            return None
        attachments = message.get("attachments") or []
        return NormalisedMessage(
            channel=INSTAGRAM,
            business_id=business or (sender if echo else recipient),
            customer_id=recipient if echo else sender,
            external_id=str(mid),
            direction=OUTBOUND if echo else INBOUND,
            sent_at=sent_at,
            msg_type=_message_type(message),
            text=clip(message.get("text")),
            origin=LIVE,
            media_mime=(attachments[0].get("type") if attachments else None),
            reply_to_id=(message.get("reply_to") or {}).get("mid"),
        )

    if isinstance(item.get("reaction"), dict):
        r = item["reaction"]
        outbound = sender == business
        return NormalisedMessage(
            channel=INSTAGRAM,
            business_id=business,
            customer_id=recipient if outbound else sender,
            # A reaction has no id of its own; this one is stable across redelivery.
            external_id=f"reaction:{r.get('mid')}:{sender}:{item.get('timestamp')}",
            direction=OUTBOUND if outbound else INBOUND,
            sent_at=sent_at,
            msg_type="reaction",
            text=r.get("emoji"),
            origin=LIVE,
            reply_to_id=r.get("mid"),
        )

    if isinstance(item.get("postback"), dict):
        p = item["postback"]
        mid = p.get("mid") or f"postback:{sender}:{item.get('timestamp')}"
        return NormalisedMessage(
            channel=INSTAGRAM,
            business_id=business,
            customer_id=sender,
            external_id=str(mid),
            direction=INBOUND,
            sent_at=sent_at,
            msg_type="postback",
            text=clip(p.get("title")),
            origin=LIVE,
        )

    return None
