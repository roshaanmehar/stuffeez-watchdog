"""WhatsApp Cloud API webhook format — what 360dialog forwards and what Meta sends directly.

Fields handled (``entry[].changes[].field``):

* ``messages`` — inbound customer messages. ``statuses`` (delivery receipts for
  API-sent messages) are counted as ignored: phase 1 sends nothing.
* ``smb_message_echoes`` — messages staff sent from the WhatsApp Business app
  or a linked device. This is the "answered" signal.
* ``history`` — the one-time import of up to six months of chats, or an
  ``errors`` entry when the business declined to share history.
* ``smb_app_state_sync`` — the phone's address book (names staff saved).
* ``account_update`` — lifecycle events; PARTNER_REMOVED and similar mean the
  watchdog has gone blind and are marked urgent.

Two other shapes are accepted because 360dialog's own docs show them: the
partner envelope ``{"id", "event", "data"}``, and the sandbox's trimmed body
with ``messages``/``statuses`` at the top level.

``business_id`` is the shop's own phone number (digits), not the
provider-specific phone_number_id, so switching provider does not split every
conversation in two.

Customers are keyed by phone number (digits). When a payload carries only a
business-scoped user id (BSUID, which arrived with WhatsApp usernames), the
key is ``u:<BSUID>`` and the store resolves it to a number it has already seen
beside that BSUID.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Iterable

from ..models import HISTORY, LIVE, WHATSAPP, AccountEvent, ContactUpdate, NormalisedBatch, NormalisedMessage
from ..waits import INBOUND, OUTBOUND
from . import clip, digits, from_epoch

MEDIA_TYPES = ("image", "video", "audio", "document", "sticker", "voice")

URGENT_ACCOUNT_WORDS = ("REMOVED", "OFFBOARD", "DISCONNECT", "DELETED", "BAN", "RESTRICT", "DISABLED", "UNINSTALLED")


def customer_key(phone: str | None, user_id: str | None) -> str | None:
    if phone:
        return phone
    if user_id:
        return "u:" + user_id
    return None


def text_of(m: dict[str, Any]) -> str | None:
    t = m.get("type")
    body = m.get(t) if isinstance(m.get(t), dict) else {}
    if t == "text":
        return body.get("body")
    if t in ("image", "video", "document"):
        return body.get("caption")
    if t == "button":
        return body.get("text")
    if t == "interactive":
        for k in ("button_reply", "list_reply"):
            if isinstance(body.get(k), dict):
                return body[k].get("title")
        return None
    if t == "reaction":
        return body.get("emoji")
    if t == "location":
        return body.get("name") or body.get("address")
    if t == "order":
        return body.get("text")
    return None


def media_of(m: dict[str, Any]) -> tuple[str | None, str | None]:
    t = m.get("type")
    if t in MEDIA_TYPES and isinstance(m.get(t), dict):
        return m[t].get("id"), m[t].get("mime_type")
    return None, None


def media_link_of(m: dict[str, Any]) -> str | None:
    """YCloud adds a signed download link to each media object; Meta's own payloads do not."""
    t = m.get("type")
    if t in MEDIA_TYPES and isinstance(m.get(t), dict):
        link = m[t].get("link")
        return link if isinstance(link, str) and link.startswith("https://") else None
    return None


def msg_type_of(m: dict[str, Any]) -> str:
    return str(m.get("type") or "unknown").lower()


def _iter_changes(payload: dict[str, Any]) -> Iterable[tuple[str, dict[str, Any]]]:
    if "entry" in payload:
        for entry in payload.get("entry") or []:
            for change in entry.get("changes") or []:
                yield str(change.get("field") or ""), change.get("value") or {}
    elif "event" in payload and isinstance(payload.get("data"), dict):
        # 360dialog partner envelope: {"id", "event": "<field>", "data": <value>}
        yield str(payload["event"]), payload["data"]
    elif "messages" in payload or "statuses" in payload:
        # 360dialog sandbox: the value object without its envelope
        yield "messages", payload


def _business(value: dict[str, Any], business_numbers: tuple[str, ...]) -> str:
    meta = value.get("metadata") or {}
    return digits(meta.get("display_phone_number")) or (business_numbers[0] if business_numbers else "unknown")


def normalise(payload: dict[str, Any], business_numbers: tuple[str, ...] = ()) -> NormalisedBatch:
    batch = NormalisedBatch()
    for field, value in _iter_changes(payload):
        if field == "messages":
            batch.extend(_messages(value, business_numbers))
        elif field == "smb_message_echoes":
            batch.extend(_echoes(value, business_numbers))
        elif field == "history":
            batch.extend(_history(value, business_numbers))
        elif field == "smb_app_state_sync":
            batch.extend(_state_sync(value))
        elif field == "account_update":
            batch.extend(_account_update(value, business_numbers))
        else:
            batch.ignored += 1
    return batch


def _message(
    m: dict[str, Any],
    *,
    business: str,
    direction: str,
    phone: str | None,
    user_id: str | None,
    origin: str,
    name: str | None = None,
) -> NormalisedMessage | None:
    key = customer_key(phone, user_id)
    sent_at = from_epoch(m.get("timestamp"))
    if not key or not m.get("id") or sent_at is None:
        return None
    media_id, media_mime = media_of(m)
    return NormalisedMessage(
        channel=WHATSAPP,
        business_id=business,
        customer_id=key,
        external_id=str(m["id"]),
        direction=direction,
        sent_at=sent_at,
        msg_type=msg_type_of(m),
        text=clip(text_of(m)),
        origin=origin,
        customer_name=name,
        customer_phone=phone,
        customer_user_id=user_id,
        media_id=media_id,
        media_mime=media_mime,
        reply_to_id=(m.get("context") or {}).get("id"),
    )


def _messages(value: dict[str, Any], business_numbers: tuple[str, ...]) -> NormalisedBatch:
    batch = NormalisedBatch()
    business = _business(value, business_numbers)
    names: dict[str, str] = {}
    user_ids: dict[str, str] = {}
    for c in value.get("contacts") or []:
        wa = digits(c.get("wa_id"))
        uid = c.get("user_id")
        name = (c.get("profile") or {}).get("name")
        if wa and name:
            names[wa] = name
        if uid and name:
            names["u:" + uid] = name
        if wa and uid:
            user_ids[wa] = uid
    for m in value.get("messages") or []:
        phone = digits(m.get("from")) or None
        user_id = m.get("from_user_id") or (user_ids.get(phone) if phone else None)
        msg = _message(
            m,
            business=business,
            direction=INBOUND,
            phone=phone,
            user_id=user_id,
            origin=LIVE,
            name=names.get(phone or "") or names.get("u:" + (user_id or "")),
        )
        if msg:
            batch.messages.append(msg)
        else:
            batch.ignored += 1
    batch.ignored += len(value.get("statuses") or [])
    return batch


def _echoes(value: dict[str, Any], business_numbers: tuple[str, ...]) -> NormalisedBatch:
    batch = NormalisedBatch()
    business = _business(value, business_numbers)
    for m in value.get("message_echoes") or []:
        msg = _message(
            m,
            business=business,
            direction=OUTBOUND,
            phone=digits(m.get("to")) or None,
            user_id=m.get("to_user_id"),
            origin=LIVE,
        )
        if msg:
            batch.messages.append(msg)
        else:
            batch.ignored += 1
    return batch


def _history(value: dict[str, Any], business_numbers: tuple[str, ...]) -> NormalisedBatch:
    batch = NormalisedBatch()
    business = _business(value, business_numbers)
    ours = {business, *business_numbers}
    # Media in the history arrives later as its own webhook, still with
    # field "history" but shaped like live traffic: customer media under
    # `messages`, staff media under `message_echoes`. Same wamid as the
    # media_placeholder already stored, so the store keeps the first.
    if value.get("messages"):
        for m in _messages(value, business_numbers).messages:
            batch.messages.append(_as_history(m))
    if value.get("message_echoes"):
        for m in _echoes(value, business_numbers).messages:
            batch.messages.append(_as_history(m))
    for chunk in value.get("history") or []:
        if chunk.get("errors"):
            for err in chunk["errors"]:
                declined = err.get("code") == 2593109
                batch.account_events.append(
                    AccountEvent(
                        channel=WHATSAPP,
                        business_id=business,
                        kind="HISTORY_DECLINED" if declined else "HISTORY_ERROR",
                        detail={"code": err.get("code"), "title": err.get("title")},
                        urgent=True,
                    )
                )
            continue
        meta = chunk.get("metadata") or {}
        if meta:
            batch.account_events.append(
                AccountEvent(
                    channel=WHATSAPP,
                    business_id=business,
                    kind="HISTORY_PROGRESS",
                    detail={k: meta.get(k) for k in ("phase", "chunk_order", "progress")},
                )
            )
        for thread in chunk.get("threads") or []:
            context = thread.get("context") or {}
            thread_phone = digits(context.get("wa_id") or thread.get("id")) or None
            thread_user = context.get("user_id") or thread.get("user_id")
            for m in thread.get("messages") or []:
                frm = digits(m.get("from"))
                to = digits(m.get("to"))
                if frm and frm in ours:
                    direction = OUTBOUND
                elif frm and frm == thread_phone:
                    direction = INBOUND
                elif to and to == thread_phone:
                    direction = OUTBOUND
                elif m.get("from_user_id") and m.get("from_user_id") == thread_user:
                    direction = INBOUND
                else:
                    direction = INBOUND
                user_id = m.get("from_user_id") if direction == INBOUND else m.get("to_user_id")
                msg = _message(
                    m,
                    business=business,
                    direction=direction,
                    phone=thread_phone,
                    user_id=user_id or thread_user,
                    origin=HISTORY,
                )
                if msg:
                    batch.messages.append(msg)
                else:
                    batch.ignored += 1
    return batch


def _as_history(m: NormalisedMessage) -> NormalisedMessage:
    return replace(m, origin=HISTORY)


def _state_sync(value: dict[str, Any]) -> NormalisedBatch:
    batch = NormalisedBatch()
    for item in value.get("state_sync") or []:
        if item.get("type") not in (None, "contact"):
            batch.ignored += 1
            continue
        c = item.get("contact") or {}
        phone = digits(c.get("phone_number")) or None
        key = customer_key(phone, c.get("user_id"))
        if not key:
            batch.ignored += 1
            continue
        removed = item.get("action") == "remove"
        batch.contacts.append(
            ContactUpdate(
                channel=WHATSAPP,
                customer_id=key,
                display_name=None if removed else (c.get("full_name") or c.get("first_name")),
                source="address_book",
                phone=phone,
            )
        )
    return batch


def _account_update(value: dict[str, Any], business_numbers: tuple[str, ...]) -> NormalisedBatch:
    batch = NormalisedBatch()
    kind = str(value.get("event") or "UNKNOWN").upper()
    business = digits(value.get("phone_number")) or (business_numbers[0] if business_numbers else "unknown")
    batch.account_events.append(
        AccountEvent(
            channel=WHATSAPP,
            business_id=business,
            kind=kind,
            detail={k: v for k, v in value.items() if k in ("event", "phone_number", "waba_info", "disconnection_info")},
            urgent=any(w in kind for w in URGENT_ACCOUNT_WORDS),
        )
    )
    return batch
