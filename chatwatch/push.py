"""Web Push: alerts as phone notifications through the staff app.

The app subscribes each phone's browser with the server's VAPID public key;
the subscription (an https endpoint at Google, Apple or Mozilla plus two keys)
is stored per person. Sending signs a request with the VAPID private key and
encrypts the payload for that subscription. No Firebase project or app store
is involved, and it costs nothing.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Callable

import psycopg
from pywebpush import WebPushException, webpush

from .alerts import AUDIENCE, STAFF, TTL_SECONDS, AlertBatch, AlertSender, LogSender, notification

log = logging.getLogger(__name__)


def _subscriptions(conn: psycopg.Connection, roles: tuple[str, ...], clerk_user_id: str | None = None) -> list[dict[str, Any]]:
    sql = (
        "select p.id, p.endpoint, p.p256dh, p.auth from push_subscriptions p"
        " join staff s using (clerk_user_id)"
        " where s.status = 'active' and s.alerts and s.role = any(%s)"
    )
    params: list[Any] = [list(roles)]
    if clerk_user_id:
        sql += " and s.clerk_user_id = %s"
        params.append(clerk_user_id)
    return conn.execute(sql, params).fetchall()


@dataclass
class WebPushSender:
    conn: psycopg.Connection
    vapid_private_key: str
    vapid_subject: str
    name: str = "webpush"
    send_fn: Callable[..., Any] | None = None  # None: pywebpush.webpush, looked up when sending
    only_user: str | None = None  # a test notification to one person

    def send(self, batch: AlertBatch) -> int:
        roles = AUDIENCE[batch.kind] if not self.only_user else ("staff", "manager")
        subs = _subscriptions(self.conn, roles, self.only_user)
        if not subs and batch.kind == STAFF and not self.only_user:
            # Nobody on the floor has notifications on: tell the managers
            # rather than nobody.
            subs = _subscriptions(self.conn, ("manager",))
        if not subs:
            raise RuntimeError(f"nobody has notifications turned on for {batch.kind} alerts")
        payload = json.dumps(notification(batch), ensure_ascii=False)
        send = self.send_fn or webpush
        delivered = 0
        for s in subs:
            try:
                send(
                    subscription_info={"endpoint": s["endpoint"], "keys": {"p256dh": s["p256dh"], "auth": s["auth"]}},
                    data=payload,
                    vapid_private_key=self.vapid_private_key,
                    vapid_claims={"sub": self.vapid_subject},
                    ttl=TTL_SECONDS.get(batch.kind, 600),
                    headers={"Urgency": "high"},
                    timeout=10,
                )
                delivered += 1
                self.conn.execute(
                    "update push_subscriptions set last_success_at = now(), failures = 0 where id = %s", (s["id"],)
                )
            except WebPushException as exc:
                status = getattr(exc.response, "status_code", None)
                if status in (404, 410):
                    # The phone unsubscribed or the browser data was cleared.
                    self.conn.execute("delete from push_subscriptions where id = %s", (s["id"],))
                    log.info("push subscription %s is gone (HTTP %s); removed", s["id"], status)
                else:
                    self.conn.execute("update push_subscriptions set failures = failures + 1 where id = %s", (s["id"],))
                    log.warning("push to subscription %s failed: HTTP %s", s["id"], status)
            except Exception as exc:  # noqa: BLE001 — one bad endpoint must not stop the rest
                self.conn.execute("update push_subscriptions set failures = failures + 1 where id = %s", (s["id"],))
                log.warning("push to subscription %s failed: %s", s["id"], type(exc).__name__)
        if delivered == 0:
            raise RuntimeError(f"no device received the {batch.kind} alert")
        return delivered


def make_sender(settings, conn: psycopg.Connection) -> AlertSender:
    if settings.alerts_enabled:
        if not (settings.vapid_private_key and settings.vapid_public_key):
            raise ValueError("ALERTS_ENABLED is on but the VAPID keys are not set")
        return WebPushSender(conn, settings.vapid_private_key, settings.vapid_subject)
    return LogSender()
