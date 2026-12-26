"""Read-only figures for the dashboard and the SLA tick.

"Over threshold" here is ``sla.breached`` on business-hours seconds, the same
test the alerts use, so a chat the dashboard counts as missed is one somebody
was paged about (or would have been, for history).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import psycopg

from . import sla
from .alerts import customer_label
from .config import Settings


@dataclass(frozen=True)
class WaitingRow:
    conversation_id: int
    channel: str
    label: str
    waiting_since: datetime
    origin: str
    status: str  # live | stale | history
    business_waited: int
    wall_waited: int
    unanswered: int
    alerted: tuple[str, ...]
    breached: bool  # past the staff threshold in business time
    preview: str | None = None  # latest customer message, or what kind it was
    phone: str | None = None
    acked_by: str | None = None  # who tapped On it for this wait
    acked_at: datetime | None = None
    name: str | None = None  # the name staff saved, or the customer's profile name


WAITING_SQL = """
select c.id, c.channel, c.customer_id, c.customer_name, c.customer_phone, c.waiting_since, c.waiting_origin,
       (select ct.display_name from contacts ct
         where ct.channel = c.channel and ct.customer_id in (c.customer_id, c.customer_phone)
           and ct.display_name is not null
         order by ct.updated_at desc limit 1) as saved_name,
       (select coalesce(array_agg(distinct a.kind), '{}') from alerts a
         where a.conversation_id = c.id and a.sent_at >= c.waiting_since) as alerted,
       (select count(*) from messages m
         where m.conversation_id = c.id and m.direction = 'in' and m.sent_at >= c.waiting_since) as unanswered,
       (select coalesce(m.text, '[' || m.msg_type || ']') from messages m
         where m.conversation_id = c.id and m.direction = 'in' order by m.sent_at desc limit 1) as preview,
       (select coalesce(st.display_name, 'Someone') from acknowledgements a left join staff st using (clerk_user_id)
         where a.conversation_id = c.id and a.acked_at >= c.waiting_since order by a.acked_at desc limit 1) as acked_by,
       (select max(a.acked_at) from acknowledgements a
         where a.conversation_id = c.id and a.acked_at >= c.waiting_since) as acked_at
  from conversations c
 where c.state = 'waiting'
 order by c.waiting_since
"""


KIND_WORDS = {"audio": "Voice note", "image": "Photo", "video": "Video", "document": "Document",
              "sticker": "Sticker", "location": "Location", "contacts": "Contact card", "unsupported": "A message WhatsApp cannot show here",
              "media_placeholder": "A picture or file", "order": "Cart order", "postback": "Button tap"}


def _preview(raw: str | None) -> str | None:
    """The customer's latest message; a [type] marker becomes a word."""
    if raw and raw.startswith("[") and raw.endswith("]"):
        return KIND_WORDS.get(raw[1:-1], "A message")
    return raw


def waiting(conn: psycopg.Connection, settings: Settings, now: datetime) -> list[WaitingRow]:
    out = []
    th = settings.thresholds
    for r in conn.execute(WAITING_SQL):
        ow = sla.OpenWait(r["id"], r["channel"], "", r["waiting_since"], r["waiting_origin"] or "live")
        business = settings.hours.business_seconds(r["waiting_since"], now)
        out.append(
            WaitingRow(
                conversation_id=r["id"],
                channel=r["channel"],
                label=customer_label(
                    r["channel"],
                    r["customer_id"],
                    r["saved_name"],
                    r["customer_name"],
                    r["customer_phone"],
                    settings.alert_show_full_number,
                ),
                waiting_since=r["waiting_since"],
                origin=ow.origin,
                status=sla.wait_status(ow, now, th),
                business_waited=business,
                wall_waited=int((now - r["waiting_since"]).total_seconds()),
                unanswered=r["unanswered"],
                alerted=tuple(sorted(r["alerted"] or ())),
                breached=sla.breached(business, th),
                preview=_preview(r["preview"]),
                phone=r["customer_phone"],
                acked_by=r["acked_by"],
                acked_at=r["acked_at"],
                name=r["saved_name"] or r["customer_name"],
            )
        )
    return out


STATS_SQL = """
select channel,
       count(*) as waits,
       count(*) filter (where answered_at is not null and answer_type is distinct from 'dismissed') as answered,
       count(*) filter (where answer_type = 'dismissed') as dismissed,
       count(*) filter (where answered_at is null) as unanswered,
       count(*) filter (where out_of_hours) as out_of_hours,
       count(*) filter (where business_response_seconds >= %(staff)s) as breached_answered,
       percentile_cont(0.5) within group (order by business_response_seconds)
         filter (where answered_at is not null and answer_type is distinct from 'dismissed') as median_business,
       percentile_cont(0.9) within group (order by business_response_seconds)
         filter (where answered_at is not null and answer_type is distinct from 'dismissed') as p90_business,
       percentile_cont(0.5) within group (order by response_seconds)
         filter (where answered_at is not null and answer_type is distinct from 'dismissed') as median_wall,
       percentile_cont(0.9) within group (order by response_seconds)
         filter (where answered_at is not null and answer_type is distinct from 'dismissed') as p90_wall
  from waits
 where started_at >= %(since)s and started_at < %(until)s and origin = %(origin)s
 group by grouping sets ((channel), ())
"""


def response_stats(
    conn: psycopg.Connection, settings: Settings, since: datetime, until: datetime, origin: str = "live"
) -> dict[str, dict[str, Any]]:
    """Keyed by channel, plus "all". Response times exclude dismissed waits."""
    out: dict[str, dict[str, Any]] = {}
    params = {"staff": settings.sla_staff_seconds, "since": since, "until": until, "origin": origin}
    for r in conn.execute(STATS_SQL, params):
        out[r["channel"] or "all"] = dict(r)
    return out


DAILY_SQL = """
select (started_at at time zone %(tz)s)::date as day, channel,
       count(*) as waits,
       count(*) filter (where out_of_hours) as out_of_hours,
       count(*) filter (where business_response_seconds >= %(staff)s) as breached_answered,
       count(*) filter (where answered_at is null) as unanswered
  from waits
 where started_at >= %(since)s and origin = 'live'
 group by 1, 2
 order by 1 desc, 2
"""


def daily(conn: psycopg.Connection, settings: Settings, now: datetime, days: int = 14) -> list[dict[str, Any]]:
    """Per shop-day and channel: chats, over threshold (answered late or still
    open past it), out of hours, still unanswered."""
    since = now - timedelta(days=days)
    rows = {(r["day"], r["channel"]): dict(r) for r in conn.execute(
        DAILY_SQL, {"tz": settings.business_tz, "staff": settings.sla_staff_seconds, "since": since}
    )}
    for w in waiting(conn, settings, now):
        if w.origin != "live" or w.waiting_since < since:
            continue
        key = (w.waiting_since.astimezone(settings.hours.tz).date(), w.channel)
        if key in rows and sla.breached(w.business_waited, settings.thresholds):
            rows[key]["breached_open"] = rows[key].get("breached_open", 0) + 1
    out = []
    for r in rows.values():
        r["breached"] = r["breached_answered"] + r.get("breached_open", 0)
        out.append(r)
    out.sort(key=lambda r: (r["day"], r["channel"]), reverse=True)
    return out


def health(conn: psycopg.Connection) -> dict[str, Any]:
    q = conn.execute(
        "select"
        " (select max(received_at) from raw_events where channel = 'whatsapp' and status <> 'captured') as last_whatsapp,"
        " (select max(received_at) from raw_events where channel = 'instagram') as last_instagram,"
        " (select count(*) from raw_events where status = 'pending') as pending,"
        " (select count(*) from raw_events where status = 'failed') as failed,"
        " (select count(*) from raw_events where status = 'quarantined') as quarantined,"
        " (select max(beat_at) from worker_heartbeat) as worker_beat,"
        " (select max((detail->>'progress')::numeric) from account_events where kind = 'HISTORY_PROGRESS') as history_progress,"
        " (select count(*) from messages where origin = 'history') as history_messages"
    ).fetchone()
    urgent = conn.execute(
        "select kind, detail, received_at from account_events where urgent order by received_at desc limit 5"
    ).fetchall()
    return {**dict(q), "urgent_events": [dict(u) for u in urgent]}
