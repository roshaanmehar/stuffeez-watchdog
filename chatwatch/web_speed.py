"""Proof that alerts are quick: the phone's receipts, a chat's alert timeline,
the managers' Speed view, and the timed test alert (chatwatch/deliveries.py).
Registered on the app in chatwatch/web.py.
"""

# No "from __future__ import annotations": FastAPI must see the Depends() in
# each route's signature, and the dependencies are local to register().
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated

from fastapi import Body, Depends, HTTPException, Response
from fastapi.responses import FileResponse

from . import deliveries, fastclock, store
from .alerts import AlertBatch
from .push import WebPushSender

STATIC = Path(__file__).parent / "static"


def register(app, db, settings_fn, active_staff, manager) -> None:

    @app.post("/api/alerts/receipt", status_code=204)
    def receipt(k: str, t: str, e: str, at: int | None = None, a: str | None = None):
        """Called by the phone's service worker, which has no sign-in: the key is
        random and signed, so a receipt cannot be made up."""
        if e not in deliveries.EVENTS or not deliveries.receipt_ok(settings_fn().cron_secret, k, t):
            raise HTTPException(403, "not a receipt we asked for")
        phone_at = None
        if at is not None and 0 < at < 10**14:
            phone_at = datetime.fromtimestamp(at / 1000, timezone.utc)
        action = a if a in deliveries.TAP_ACTIONS else None
        with db() as conn:
            deliveries.save_receipt(conn, k, e, action, phone_at)
        return Response(status_code=204)

    @app.get("/alerts-sw.js")
    def alerts_service_worker():
        # Imported by sw.js; never cached, so a change reaches phones with it.
        return FileResponse(STATIC / "alerts-sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    @app.get("/api/conversations/{conversation_id}/timeline")
    def chat_timeline(conversation_id: int, person: Annotated[dict, Depends(active_staff)]):
        with db() as conn:
            return {"timeline": deliveries.timeline(conn, conversation_id)}

    @app.get("/api/speed")
    def speed(person: Annotated[dict, Depends(manager)], days: int = 7):
        days = days if days in (1, 7, 30) else 7
        now = store.utcnow()
        with db() as conn:
            return {"days": days, "phones": deliveries.speed(conn, now - timedelta(days=days), now),
                    "clock": fastclock.status(conn)}

    @app.post("/api/alerts/test")
    def test_alert(person: Annotated[dict, Depends(active_staff)], payload: Annotated[dict, Body()] = None):
        """A test alert to this phone (or, without its endpoint, all of this
        person's phones), timed like a real one."""
        s = settings_fn()
        if not (s.vapid_private_key and s.vapid_public_key):
            raise HTTPException(503, "VAPID keys are not set on the server")
        endpoint = (payload or {}).get("endpoint") or None
        with db() as conn:
            sender = WebPushSender(conn, s.vapid_private_key, s.vapid_subject, only_user=person["clerk_user_id"],
                                   only_endpoint=endpoint, ack_secret=s.cron_secret, purpose="test")
            try:
                n = sender.send(AlertBatch(kind="staff", title="Test alert", lines=("Notifications work on this phone.",)))
            except RuntimeError as exc:
                raise HTTPException(409, "This phone does not have alerts turned on." if endpoint else str(exc))
        return {"delivered": n, "keys": [d.key for d in sender.sent if d.error is None]}

    @app.get("/api/alerts/test/{key}")
    def test_alert_result(key: str, person: Annotated[dict, Depends(active_staff)]):
        with db() as conn:
            result = deliveries.test_result(conn, key, person["clerk_user_id"])
        if result is None:
            raise HTTPException(404, "No such test alert.")
        return result
