"""How fast each alert reached each phone (migration 011).

The push sender gives every notification it sends a random key and records a
delivery: who, which phone, when it went out, what the push service said and
how long that took. The notification carries a signed receipt link; the
phone's service worker calls it once the notification is on screen (or could
not be shown) and again when somebody taps it (static/alerts-sw.js).

Timings use our clock at both ends. "Shown" is when the receipt reached us: an
upper bound that includes the receipt's own trip, a few hundred milliseconds.
The phone's clock is kept but not trusted, since a phone's time can be off.

Read three ways: a chat's timeline (customer wrote, we received it, each alert
and each phone, On it, the reply), the managers' Speed view per phone, and the
test alert's "shown on this phone after N seconds".
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import psycopg

EVENTS = ("shown", "not_shown", "tapped")
TAP_ACTIONS = ("ack", "open", "alert")
SETTLED = timedelta(minutes=10)  # a staff alert's push lifetime: unseen after this, it was missed
MATCH = timedelta(seconds=5)  # a delivery belongs to the latest alert sent up to this much after it


def new_key() -> str:
    return secrets.token_urlsafe(12)


def receipt_signature(secret: str, key: str) -> str:
    derived = hmac.new(secret.encode(), b"receipt", hashlib.sha256).digest()
    return hmac.new(derived, key.encode(), hashlib.sha256).hexdigest()[:32]


def receipt_url(secret: str, key: str) -> str:
    return f"/api/alerts/receipt?k={key}&t={receipt_signature(secret, key)}"


def receipt_ok(secret: str, key: str, signature: str) -> bool:
    return bool(secret and key) and secrets.compare_digest(signature, receipt_signature(secret, key))


def device_label(user_agent: str | None) -> str:
    """'Android, Chrome' from a browser's user agent: enough to tell a person's
    phones apart and to pick the right fix, nothing more."""
    ua = user_agent or ""
    system = next((name for marker, name in (
        ("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
        ("Macintosh", "Mac"), ("CrOS", "Chromebook"), ("Linux", "Linux"),
    ) if marker in ua), "Unknown device")
    browser = next((name for marker, name in (
        ("SamsungBrowser", "Samsung Internet"), ("EdgA/", "Edge"), ("Edg/", "Edge"), ("OPR/", "Opera"),
        ("FxiOS", "Firefox"), ("Firefox/", "Firefox"), ("CriOS", "Chrome"), ("Chrome/", "Chrome"), ("Safari/", "Safari"),
    ) if marker in ua), None)
    return f"{system}, {browser}" if browser else system


@dataclass(frozen=True)
class Delivery:
    key: str
    kind: str
    conversation_id: int | None
    clerk_user_id: str
    subscription_id: int | None
    device: str
    sent_at: datetime
    push_ms: int | None
    push_status: int | None
    error: str | None


def record(conn: psycopg.Connection, rows: list[Delivery]) -> None:
    if not rows:
        return
    with conn.cursor() as cur:
        cur.executemany(
            "insert into alert_deliveries (delivery_key, kind, conversation_id, clerk_user_id, subscription_id,"
            " device, sent_at, push_ms, push_status, error) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [(r.key, r.kind, r.conversation_id, r.clerk_user_id, r.subscription_id, r.device, r.sent_at,
              r.push_ms, r.push_status, r.error) for r in rows],
        )


def save_receipt(conn: psycopg.Connection, key: str, event: str, action: str | None, phone_at: datetime | None) -> bool:
    """The first receipt of each kind counts; a repeat changes nothing."""
    row = conn.execute(
        "insert into alert_receipts (delivery_key, event, action, phone_at) values (%s, %s, %s, %s)"
        " on conflict (delivery_key, event) do nothing returning id",
        (key, event, action if event == "tapped" else None, phone_at),
    ).fetchone()
    return row is not None


def _seconds(later: datetime | None, earlier: datetime | None) -> float | None:
    return None if later is None or earlier is None else round((later - earlier).total_seconds(), 1)


_PHONES = (
    "select d.delivery_key, d.kind, d.sent_at, d.push_ms, d.push_status, d.error, d.device, d.clerk_user_id,"
    " coalesce(st.display_name, 'Someone') as name,"
    " s.received_at as shown_at, s.phone_at as phone_shown_at, ns.received_at as not_shown_at,"
    " t.received_at as tapped_at, t.action as tap_action"
    " from alert_deliveries d"
    " left join staff st on st.clerk_user_id = d.clerk_user_id"
    " left join alert_receipts s on s.delivery_key = d.delivery_key and s.event = 'shown'"
    " left join alert_receipts ns on ns.delivery_key = d.delivery_key and ns.event = 'not_shown'"
    " left join alert_receipts t on t.delivery_key = d.delivery_key and t.event = 'tapped'"
)


def _phone(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": r["name"],
        "device": r["device"],
        "sent_at": r["sent_at"],
        "push_ms": r["push_ms"],
        "accepted": r["error"] is None,
        "error": r["error"],
        "shown_at": r["shown_at"],
        "shown_seconds": _seconds(r["shown_at"], r["sent_at"]),
        "not_shown": r["not_shown_at"] is not None and r["shown_at"] is None,
        "tapped_seconds": _seconds(r["tapped_at"], r["sent_at"]),
        "tap_action": r["tap_action"],
    }


def timeline(conn: psycopg.Connection, conversation_id: int) -> dict[str, Any] | None:
    """The latest wait of one chat, step by step, each phone with its own times."""
    w = conn.execute(
        "select started_at, first_message_id, origin, answered_at, answer_type from waits"
        " where conversation_id = %s order by started_at desc limit 1",
        (conversation_id,),
    ).fetchone()
    if w is None:
        return None
    first = conn.execute(
        "select received_at from messages where conversation_id = %s and external_id = %s",
        (conversation_id, w["first_message_id"]),
    ).fetchone()
    alerts = [
        {"kind": a["kind"], "sent_at": a["sent_at"], "recipients": a["recipients"], "phones": []}
        for a in conn.execute(
            "select kind, sent_at, recipients from alerts where conversation_id = %s and kind in ('staff', 'manager')"
            " and sent_at >= %s order by sent_at",
            (conversation_id, w["started_at"]),
        )
    ]
    for r in conn.execute(_PHONES + " where d.conversation_id = %s and d.sent_at >= %s order by d.sent_at",
                          (conversation_id, w["started_at"])):
        owner = None
        for a in alerts:
            if a["kind"] == r["kind"] and a["sent_at"] <= r["sent_at"] + MATCH:
                owner = a
        if owner is None:  # sent, but the alert was not recorded (nobody received it): show it anyway
            owner = {"kind": r["kind"], "sent_at": r["sent_at"], "recipients": 0, "phones": []}
            alerts.append(owner)
            alerts.sort(key=lambda a: a["sent_at"])
        owner["phones"].append(_phone(r))
    acks = conn.execute(
        "select coalesce(st.display_name, 'Someone') as name, a.acked_at from acknowledgements a"
        " left join staff st using (clerk_user_id) where a.conversation_id = %s and a.acked_at >= %s order by a.acked_at",
        (conversation_id, w["started_at"]),
    ).fetchall()
    return {
        "started_at": w["started_at"],
        "received_at": first["received_at"] if first else None,
        "origin": w["origin"],
        "answered_at": w["answered_at"],
        "answer_type": w["answer_type"],
        "alerts": alerts,
        "acks": [dict(a) for a in acks],
    }


def test_result(conn: psycopg.Connection, key: str, clerk_user_id: str) -> dict[str, Any] | None:
    r = conn.execute(_PHONES + " where d.delivery_key = %s and d.clerk_user_id = %s and d.kind = 'test'",
                     (key, clerk_user_id)).fetchone()
    return _phone(r) if r else None


# -- the Speed view ---------------------------------------------------------------------------------------

def advice(device: str, row: dict[str, Any]) -> tuple[str, str] | None:
    """('bad' or 'warn', what to do) for a phone that is missing alerts or
    getting them late; None when it is fine. Every concern names its fix."""
    accepted = row["sent"] - row["refused"]
    android = device.startswith("Android")
    apple = device.startswith(("iPhone", "iPad"))
    if row["sent"] and not accepted:
        return ("bad", "The push service refused every alert to this phone. On it, open Chats, Settings, "
                       "turn alerts off and on again, then send a test alert.")
    if row["not_shown"]:
        return ("bad", "Alerts reach this phone but are not shown: notifications for this site are turned off. "
                       + ("In Android Settings, Apps, Chrome, Notifications, allow them and allow this site." if android
                          else "In Settings, Notifications, Chats, allow notifications." if apple
                          else "Allow notifications for this site in the browser's settings."))
    if accepted >= 3 and row["missed"] / accepted >= 0.2:
        return ("bad", "This phone misses alerts. "
                       + ("Battery saving is the usual cause: in Android Settings, Apps, Chrome, Battery, choose Unrestricted." if android
                          else "Open Chats from its home-screen icon, and check that Focus and Low Power Mode allow Chats." if apple
                          else "Keep the browser running; a closed browser cannot show alerts."))
    if row["typical"] is not None and row["typical"] > 30:
        return ("warn", "Alerts reach this phone late. "
                        + ("In Android Settings, Apps, Chrome, Battery, choose Unrestricted so Android stops holding them back." if android
                           else "Check that Low Power Mode is off and Focus allows Chats." if apple
                           else "Check the computer is not asleep or on battery saving."))
    if not row["still_subscribed"]:
        return ("warn", "This phone no longer has alerts turned on. Turn them on again in Chats, Settings.")
    return None


def speed(conn: psycopg.Connection, since: datetime, now: datetime) -> list[dict[str, Any]]:
    """Per phone since ``since``: alerts sent, shown, missed, and how long they took."""
    rows = conn.execute(
        "select d.subscription_id, d.clerk_user_id, coalesce(st.display_name, 'Someone') as name,"
        " (array_agg(d.device order by d.sent_at desc))[1] as device,"
        " count(*) as sent,"
        " count(*) filter (where d.error is not null) as refused,"
        " count(s.id) as shown,"
        " count(*) filter (where ns.id is not null and s.id is null) as not_shown,"
        " count(*) filter (where s.id is null and ns.id is null and d.error is null and d.sent_at < %(settled)s) as missed,"
        " percentile_cont(0.5) within group (order by extract(epoch from s.received_at - d.sent_at)) as typical,"
        " percentile_cont(0.9) within group (order by extract(epoch from s.received_at - d.sent_at)) as p90,"
        " max(extract(epoch from s.received_at - d.sent_at)) as slowest,"
        " max(s.received_at) as last_shown,"
        " max(d.sent_at) as last_sent,"
        " bool_or(p.id is not null) as still_subscribed"
        " from alert_deliveries d"
        " left join alert_receipts s on s.delivery_key = d.delivery_key and s.event = 'shown'"
        " left join alert_receipts ns on ns.delivery_key = d.delivery_key and ns.event = 'not_shown'"
        " left join staff st on st.clerk_user_id = d.clerk_user_id"
        " left join push_subscriptions p on p.id = d.subscription_id"
        " where d.sent_at >= %(since)s"
        " group by d.subscription_id, d.clerk_user_id, st.display_name"
        " order by coalesce(st.display_name, 'Someone'), max(d.sent_at) desc",
        {"since": since, "settled": now - SETTLED},
    ).fetchall()
    out = []
    for r in rows:
        r = dict(r)
        for k in ("typical", "p90", "slowest"):
            r[k] = None if r[k] is None else round(float(r[k]), 1)
        verdict = advice(r["device"] or "", r)
        r["tone"], r["advice"] = verdict if verdict else ("good", None)
        del r["subscription_id"]
        out.append(r)
    return out
