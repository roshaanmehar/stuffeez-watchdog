"""The staff app's chat screen, media, "On it", shop settings, Numbers, and the
public privacy pages. Registered on the app in chatwatch/web.py.
"""


import secrets
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

import httpx
from fastapi import Body, Depends, HTTPException
from fastapi.responses import FileResponse, Response

from . import metrics, push, shop_settings, store
from .alerts import customer_label
from .config import Settings

STATIC = Path(__file__).parent / "static"


def register(app, db, settings_fn, active_staff, manager) -> None:
    """Add these routes to ``app``. ``db`` opens a connection; the two
    dependencies are web.py's, so sign-in is checked the same way everywhere."""

    # -- one chat ---------------------------------------------------------------------

    @app.get("/api/conversations/{conversation_id}")
    def conversation(conversation_id: int, person: Annotated[dict, Depends(active_staff)]):
        now = store.utcnow()
        with db() as conn:
            s = shop_settings.effective(conn, settings_fn())
            c = conn.execute(
                "select c.*, (select ct.display_name from contacts ct where ct.channel = c.channel"
                " and ct.customer_id in (c.customer_id, c.customer_phone) and ct.display_name is not null"
                " order by ct.updated_at desc limit 1) as saved_name from conversations c where c.id = %s",
                (conversation_id,),
            ).fetchone()
            if c is None:
                raise HTTPException(404, "That chat is not here any more.")
            rows = conn.execute(
                "select id, direction, sent_at, msg_type, text, sent_via, media_url is not null as has_media, media_mime,"
                " reply_to_id, origin, external_id from messages where conversation_id = %s"
                " order by sent_at desc, id desc limit 300",
                (conversation_id,),
            ).fetchall()
            acks = conn.execute(
                "select coalesce(st.display_name, 'Someone') as name, a.acked_at from acknowledgements a"
                " left join staff st using (clerk_user_id) where a.conversation_id = %s order by a.acked_at desc limit 5",
                (conversation_id,),
            ).fetchall()
        waiting_since = c["waiting_since"]
        return {
            "conversation": {
                "id": c["id"],
                "channel": c["channel"],
                "name": c["saved_name"] or c["customer_name"],
                "phone": c["customer_phone"],
                "customer_id": c["customer_id"],
                "label": customer_label(c["channel"], c["customer_id"], c["saved_name"], c["customer_name"], c["customer_phone"], True),
                "state": c["state"],
                "waiting_since": waiting_since,
                "business_waited_seconds": s.hours.business_seconds(waiting_since, now) if waiting_since else None,
                "acked": [dict(a) for a in acks if waiting_since and a["acked_at"] >= waiting_since],
            },
            "messages": [dict(r) for r in reversed(rows)],
            "media_available": True,
        }

    @app.get("/api/media/{message_id}")
    def media(message_id: int, person: Annotated[dict, Depends(active_staff)]):
        """A WhatsApp voice note, picture, video or document, fetched from YCloud's
        signed link on the server. The phone never sees the link."""
        with db() as conn:
            row = conn.execute("select channel, media_url, media_mime from messages where id = %s", (message_id,)).fetchone()
        # Only the providers' own signed links: YCloud's, and Texnity's on Google Cloud Storage.
        if row is None or not row["media_url"] or not row["media_url"].startswith(("https://api.ycloud.com/", "https://storage.googleapis.com/")):
            raise HTTPException(404, "This file is not stored here. Open the chat in WhatsApp to see it.")
        try:
            r = httpx.get(row["media_url"], timeout=20, follow_redirects=True)
        except httpx.HTTPError:
            raise HTTPException(502, "WhatsApp's file server did not answer. Try again.")
        if r.status_code != 200:
            raise HTTPException(404, "WhatsApp no longer has this file. Open the chat in WhatsApp to see it.")
        if len(r.content) > 4_000_000:
            raise HTTPException(413, "This file is too large to show here. Open the chat in WhatsApp to see it.")
        kind = r.headers.get("content-type") or row["media_mime"] or "application/octet-stream"
        return Response(r.content, media_type=kind, headers={"Cache-Control": "private, max-age=86400"})

    # -- "On it" ----------------------------------------------------------------------------

    def _ack(conn, conversation_id: int, clerk_user_id: str) -> None:
        exists = conn.execute("select 1 from conversations where id = %s", (conversation_id,)).fetchone()
        if not exists:
            raise HTTPException(404, "That chat is not here any more.")
        conn.execute("insert into acknowledgements (conversation_id, clerk_user_id) values (%s, %s)", (conversation_id, clerk_user_id))

    @app.post("/api/conversations/{conversation_id}/ack")
    def ack(conversation_id: int, person: Annotated[dict, Depends(active_staff)]):
        with db() as conn:
            _ack(conn, conversation_id, person["clerk_user_id"])
        return {"acked": True}

    @app.post("/api/ack")
    def ack_from_notification(c: int, u: str, e: int, t: str):
        """The On it button on a notification. A service worker has no sign-in,
        so the link itself is signed for one chat, one person, a few hours."""
        expected = push.ack_signature(settings_fn().cron_secret, c, u, e)
        if not settings_fn().cron_secret or e < time.time() or not secrets.compare_digest(t, expected):
            raise HTTPException(403, "This alert has expired. Open the app to take the chat.")
        with db() as conn:
            staff = conn.execute("select status from staff where clerk_user_id = %s", (u,)).fetchone()
            if not staff or staff["status"] != "active":
                raise HTTPException(403, "This account can no longer take chats.")
            _ack(conn, c, u)
        return {"acked": True}

    # -- shop settings --------------------------------------------------------------------

    @app.get("/api/settings")
    def get_settings(person: Annotated[dict, Depends(active_staff)]):
        with db() as conn:
            s = shop_settings.effective(conn, settings_fn())
        return {"values": shop_settings.current(s), "can_edit": person["role"] == "manager", "timezone": s.business_tz}

    @app.put("/api/settings")
    def put_settings(person: Annotated[dict, Depends(manager)], changes: Annotated[dict, Body()]):
        with db() as conn:
            before = shop_settings.effective(conn, settings_fn())
            try:
                after = shop_settings.save(conn, settings_fn(), changes, by=person["clerk_user_id"])
            except shop_settings.SettingsError as exc:
                raise HTTPException(400, str(exc))
            if (before.business_hours_spec, before.closed_dates) != (after.business_hours_spec, after.closed_dates):
                # Response times are counted in open hours: recount them.
                store.recompute_all(conn, after.hours)
        return {"values": shop_settings.current(after), "can_edit": True, "timezone": after.business_tz}

    # -- Numbers ----------------------------------------------------------------------------

    @app.get("/api/numbers")
    def numbers(person: Annotated[dict, Depends(active_staff)], days: int = 30):
        days = days if days in (7, 30, 90) else 30
        now = store.utcnow()
        with db() as conn:
            s = shop_settings.effective(conn, settings_fn())
            tz = s.business_tz
            local_now = now.astimezone(s.hours.tz)
            today_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
            since = today_start - timedelta(days=days - 1)
            params = {"tz": tz, "staff": s.sla_staff_seconds, "since": since, "today": today_start}
            answered = "answered_at is not null and answer_type is distinct from 'dismissed'"
            daily_rows = conn.execute(
                "select (started_at at time zone %(tz)s)::date as day, count(*) as waits,"
                f" count(*) filter (where {answered} and business_response_seconds < %(staff)s) as on_time,"
                " count(*) filter (where business_response_seconds >= %(staff)s) as late,"
                " count(*) filter (where answered_at is null) as unanswered,"
                f" percentile_cont(0.5) within group (order by business_response_seconds) filter (where {answered}) as median"
                " from waits where origin = 'live' and started_at >= %(since)s group by 1 order by 1",
                params,
            ).fetchall()
            by_day = {r["day"]: dict(r) for r in daily_rows}
            daily = []
            for i in range(days):
                d = (since + timedelta(days=i)).date()
                daily.append({"day": d, **{k: v for k, v in by_day.get(d, {"waits": 0, "on_time": 0, "late": 0, "unanswered": 0, "median": None}).items() if k != "day"}})
            heat = conn.execute(
                "select extract(isodow from started_at at time zone %(tz)s)::int as dow,"
                " extract(hour from started_at at time zone %(tz)s)::int as hour, count(*) as n"
                " from waits where started_at >= %(since)s - interval '60 days' group by 1, 2",
                params,
            ).fetchall()
            grid = [[0] * 24 for _ in range(7)]
            for r in heat:
                grid[r["dow"] - 1][r["hour"]] = r["n"]

            def summary(where: str, p: dict) -> dict[str, Any]:
                r = conn.execute(
                    "select count(*) as waits,"
                    f" count(*) filter (where {answered}) as answered,"
                    " count(*) filter (where business_response_seconds >= %(staff)s or answered_at is null) as missed,"
                    f" percentile_cont(0.5) within group (order by business_response_seconds) filter (where {answered}) as median,"
                    f" percentile_cont(0.9) within group (order by business_response_seconds) filter (where {answered}) as p90"
                    f" from waits where {where}",
                    p,
                ).fetchone()
                return dict(r)

            today = summary("origin = 'live' and started_at >= %(today)s", params)
            recent = summary("origin = 'live' and started_at >= %(since)s", params)
            before = summary("origin = 'history'", params)
            waiting_now = conn.execute(
                "select count(*) as n from conversations where state = 'waiting' and waiting_origin = 'live'"
                " and waiting_since > %s", (now - s.thresholds.stale_after,)
            ).fetchone()["n"]
        return {
            "days": days,
            "staff_seconds": s.sla_staff_seconds,
            "today": {**today, "waiting_now": waiting_now},
            "daily": daily,
            "heatmap": grid,
            "recent": recent,
            "before": before,
        }

    # -- public pages Meta asks for ------------------------------------------------------------

    @app.get("/privacy")
    def privacy():
        return FileResponse(STATIC / "privacy.html", headers={"Cache-Control": "no-cache"})

    @app.get("/data-deletion")
    def data_deletion():
        return FileResponse(STATIC / "data-deletion.html", headers={"Cache-Control": "no-cache"})
