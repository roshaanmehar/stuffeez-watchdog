"""The AI's routes. Registered on the app in chatwatch/web.py.

* ``POST /api/cron/replies``: what the database's reply clock (031) calls,
  with the alert clock's secret, or Vercel's cron secret.
* ``GET/POST /api/ai``: managers: the switches, the shop rules, what is not
  set up, and what the AI has cost (today, this month, the month's pace).
* ``GET /api/ai/runs``: managers: the latest decisions, to read trial replies.
* ``POST /api/ai/runs/{id}/rate``: managers: good or wrong.
* ``GET /api/ai/with-staff``: chats the AI is keeping out of, and until when.
* ``POST /api/ai/chats/{id}/done``: staff are done; the chat goes back to the AI.
* ``GET /api/conversations/{id}/ai``: one chat's AI panel.
"""

# No "from __future__ import annotations": FastAPI must see the Depends() in
# each route's signature, and the dependencies are local to register().
import logging
import secrets
from datetime import timedelta
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from fastapi import Body, Depends, Header, HTTPException

from .. import shop_settings, store
from . import decide, engine
from .settings import Keys, SwitchError, load, save

log = logging.getLogger("chatwatch.replies.web")

RUN_FIELDS = ("id, conversation_id, channel, turn_at, mode, created_at, category, language, action, reply_text, reason,"
              " send_status, send_error, ai_usd, send_usd, rating")


def _run(r: dict[str, Any]) -> dict[str, Any]:
    out = dict(r)
    for k in ("ai_usd", "send_usd"):
        out[k] = float(out[k] or 0)
    return out


def costs(conn, settings, now) -> dict[str, Any]:
    tz = settings.business_tz
    month = decide.month_start(now, tz)
    today = now.astimezone(ZoneInfo(tz)).replace(hour=0, minute=0, second=0, microsecond=0)
    rows = conn.execute(
        "select channel, mode, created_at >= %s as today, count(*) as runs,"
        " count(*) filter (where send_status = 'sent') as sent,"
        " count(*) filter (where send_status = 'trial' and action in ('reply', 'greet', 'close', 'handover')) as would_send,"
        " count(*) filter (where action = 'handover') as handovers,"
        " coalesce(sum(ai_usd), 0) as ai_usd, coalesce(sum(send_usd), 0) as send_usd"
        " from ai_runs where created_at >= %s group by 1, 2, 3",
        (today, month),
    ).fetchall()

    def total(rows_):
        return {
            "runs": sum(r["runs"] for r in rows_),
            "sent": sum(r["sent"] for r in rows_),
            "would_send": sum(r["would_send"] for r in rows_),
            "handovers": sum(r["handovers"] for r in rows_),
            "ai_usd": round(sum(float(r["ai_usd"]) for r in rows_), 4),
            "send_usd": round(sum(float(r["send_usd"]) for r in rows_), 4),
        }

    month_t = total(rows)
    spent = month_t["ai_usd"] + month_t["send_usd"]
    keys = Keys.from_env()
    # What trial runs would have cost to send on WhatsApp, so a manager sees the bill before going live.
    trial_wa = sum(r["would_send"] for r in rows if r["channel"] == "whatsapp" and r["mode"] == "trial")
    return {
        "today": total([r for r in rows if r["today"]]),
        "month": month_t,
        "month_usd": round(spent, 4),
        "projected_usd": round(decide.projected(spent, now, tz), 2),
        "trial_whatsapp_would_cost_usd": round(trial_wa * keys.whatsapp_reply_usd, 4),
        "whatsapp_reply_usd": keys.whatsapp_reply_usd,
        "by_channel": {
            ch: total([r for r in rows if r["channel"] == ch]) for ch in ("whatsapp", "instagram")
        },
    }


def register(app, db, settings_fn, active_staff, manager) -> None:

    @app.post("/api/cron/replies")
    def cron_replies(authorization: Annotated[str | None, Header()] = None):
        s = settings_fn()
        given = (authorization or "").encode()
        ok = any(secret and secrets.compare_digest(given, f"Bearer {secret}".encode())
                 for secret in (s.alerts_poke_secret, s.cron_secret))
        if not ok:
            raise HTTPException(401, "not the reply clock")
        with db() as conn:
            done = engine.run_due(conn, shop_settings.effective(conn, s))
        return {"replies": done}

    @app.get("/api/ai")
    def ai_get(person: Annotated[dict, Depends(manager)]):
        now = store.utcnow()
        with db() as conn:
            s = shop_settings.effective(conn, settings_fn())
            sw = load(conn)
            spent = costs(conn, s, now)
            clock = conn.execute("select due_at, poked_at from reply_clock where id").fetchone()
        keys = Keys.from_env()
        return {
            "switches": {
                "mode_whatsapp": sw.mode_whatsapp,
                "mode_instagram": sw.mode_instagram,
                "wait_seconds": sw.wait_seconds,
                "staff_hold_hours": sw.staff_hold_hours,
                "monthly_limit_usd": sw.monthly_limit_usd,
                "shop_rules": sw.shop_rules or engine.DEFAULT_RULES,
                "shop_rules_default": not sw.shop_rules,
            },
            "missing": keys.missing(),
            "models": {"sort": keys.classify_model, "reply": keys.reply_model},
            "costs": spent,
            "clock": dict(clock) if clock else None,
        }

    @app.post("/api/ai")
    def ai_save(person: Annotated[dict, Depends(manager)], payload: Annotated[dict, Body()]):
        changes = dict(payload or {})
        if changes.get("shop_rules", None) is not None and changes["shop_rules"].strip() == engine.DEFAULT_RULES.strip():
            changes["shop_rules"] = ""  # unchanged from the default: keep following the default
        with db() as conn:
            try:
                sw = save(conn, changes, person["clerk_user_id"])
            except SwitchError as exc:
                raise HTTPException(400, str(exc))
            engine.refresh_clock(conn, sw, store.utcnow())
        log.info("AI switches changed by %s: %s", person["clerk_user_id"], sorted(changes))
        return {"ok": True}

    @app.get("/api/ai/runs")
    def ai_runs(person: Annotated[dict, Depends(manager)], limit: int = 50, mode: str | None = None):
        limit = max(1, min(limit, 200))
        with db() as conn:
            rows = conn.execute(
                f"select r.{RUN_FIELDS.replace(', ', ', r.')}, c.customer_name, c.customer_phone from ai_runs r"
                " join conversations c on c.id = r.conversation_id"
                " where (%s::text is null or r.mode = %s) order by r.created_at desc limit %s",
                (mode, mode, limit),
            ).fetchall()
        return {"runs": [_run(r) for r in rows]}

    @app.post("/api/ai/runs/{run_id}/rate")
    def ai_rate(run_id: int, person: Annotated[dict, Depends(manager)], payload: Annotated[dict, Body()]):
        rating = (payload or {}).get("rating")
        if rating not in ("good", "bad", None):
            raise HTTPException(400, "A reply is good or wrong.")
        with db() as conn:
            n = conn.execute("update ai_runs set rating = %s, rated_by = %s, rated_at = now() where id = %s",
                             (rating, person["clerk_user_id"], run_id)).rowcount
        if not n:
            raise HTTPException(404, "That AI reply is not here any more.")
        return {"ok": True}

    def _with_staff(conn, now, hold_hours: float) -> list[dict[str, Any]]:
        since = now - timedelta(hours=hold_hours)
        rows = conn.execute(
            "select c.id, c.channel, c.customer_name, c.customer_phone, c.customer_id, c.state, c.waiting_since,"
            " s.handover_at, s.done_at,"
            " (select max(m.sent_at) from messages m where m.conversation_id = c.id and m.direction = 'out'"
            "   and m.sent_via is distinct from 'api' and m.msg_type not in"
            "   ('dismissed', 'automated', 'system', 'reaction', 'ai_handover')) as staff_at"
            " from conversations c left join ai_chat_state s on s.conversation_id = c.id"
            " where s.handover_at > %s or c.last_outbound_at > %s",
            (since, since),
        ).fetchall()
        out = []
        for r in rows:
            until = decide.with_staff(r["handover_at"], r["done_at"], r["staff_at"], now, hold_hours)
            if until:
                out.append({**{k: r[k] for k in ("id", "channel", "customer_name", "customer_phone", "customer_id",
                                                  "state", "waiting_since", "handover_at", "staff_at")},
                            "until": until, "handed_over": bool(r["handover_at"] and (not r["staff_at"]
                                                                                      or r["handover_at"] >= r["staff_at"]))})
        out.sort(key=lambda x: max(t for t in (x["handover_at"], x["staff_at"]) if t), reverse=True)
        return out

    @app.get("/api/ai/with-staff")
    def with_staff(person: Annotated[dict, Depends(active_staff)]):
        now = store.utcnow()
        with db() as conn:
            sw = load(conn)
            chats = _with_staff(conn, now, sw.staff_hold_hours)
        on = [ch for ch in ("whatsapp", "instagram") if sw.mode(ch) != "off"]
        return {"ai_on": on, "hold_hours": sw.staff_hold_hours, "chats": [c for c in chats if c["channel"] in on]}

    @app.post("/api/ai/chats/{conversation_id}/done")
    def done(conversation_id: int, person: Annotated[dict, Depends(active_staff)]):
        with db() as conn:
            if not conn.execute("select 1 from conversations where id = %s", (conversation_id,)).fetchone():
                raise HTTPException(404, "That chat is not here any more.")
            conn.execute(
                "insert into ai_chat_state (conversation_id, done_at, done_by) values (%s, now(), %s)"
                " on conflict (conversation_id) do update set done_at = now(), done_by = excluded.done_by, updated_at = now()",
                (conversation_id, person["clerk_user_id"]),
            )
        return {"ok": True}

    @app.get("/api/conversations/{conversation_id}/ai")
    def chat_ai(conversation_id: int, person: Annotated[dict, Depends(active_staff)]):
        now = store.utcnow()
        with db() as conn:
            c = conn.execute("select id, channel from conversations where id = %s", (conversation_id,)).fetchone()
            if c is None:
                raise HTTPException(404, "That chat is not here any more.")
            sw = load(conn)
            msgs = engine.chat_messages(conn, conversation_id)
            until = engine.staff_until(conn, conversation_id, msgs, now, sw.staff_hold_hours)
            runs = conn.execute(
                f"select {RUN_FIELDS} from ai_runs where conversation_id = %s order by turn_at desc limit 10",
                (conversation_id,),
            ).fetchall()
        return {
            "mode": sw.mode(c["channel"]),
            "with_staff_until": until,
            "hold_hours": sw.staff_hold_hours,
            "can_rate": person.get("role") == "manager",
            "runs": [_run(r) for r in runs],
        }
