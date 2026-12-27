"""One Instagram message, stored once.

Instagram reaches the watchdog two ways: the webhook, which names each message
by its ``mid``, and the inbox poll, a safety net that lists each recently
updated chat's latest messages through the Conversations API under a different
id. Both copies were stored, so a chat showed each message twice, and the poll
also stored a thread's older messages again as if they had just arrived.

Now:

* the poll keeps only messages newer than its last run (instagram_api);
* store.apply_batch asks ``settle`` about every Instagram message first. A poll
  message (the only kind stored without a raw event) is skipped when the chat
  already has its twin: same direction, same text (or both without text),
  sent within TWIN_SECONDS. A webhook message whose poll twin is already stored
  takes that row over, so the chat keeps one copy under the webhook's id and
  with its detail (whether an attachment was a photo or a voice note).

``python -m chatwatch.ig_dedupe`` tidies what is already stored. It counts and
changes nothing unless given ``--apply``; it never prints a message. It
removes poll copies whose webhook twin is stored, marks the older thread
messages the poll took in as new as history (so they leave the live response
times), and recounts those chats. Run it before the webhook copies' raw events
pass RAW_EVENT_RETENTION_DAYS: the pairing relies on them.
"""

from __future__ import annotations

import argparse
import logging
from datetime import timedelta

import psycopg

from .models import INSTAGRAM, NormalisedMessage

log = logging.getLogger("chatwatch.ig_dedupe")

TWIN_SECONDS = 3  # the webhook's time is in milliseconds, the API's in whole seconds
LATE_PULL = timedelta(minutes=10)  # a poll copy stored this long after it was sent was an old message

SKIP = "skip"  # a poll copy of a stored message: do not store it
MERGED = "merged"  # a webhook message took over its stored poll copy

# The API never lists reactions as messages, so nothing is a reaction's twin.
_TWIN = (
    "select id, msg_type from messages where conversation_id = %(c)s and channel = 'instagram'"
    " and direction = %(d)s and external_id <> %(x)s and msg_type <> 'reaction'"
    " and sent_at between %(t)s - make_interval(secs => %(w)s) and %(t)s + make_interval(secs => %(w)s)"
    " and text is not distinct from %(text)s"
)


def settle(conn: psycopg.Connection, conversation_id: int, m: NormalisedMessage, text: str | None,
           raw_event_id: int | None) -> str | None:
    """SKIP, MERGED, or None to store ``m`` as usual. ``text`` is the text as it
    would be stored (None when STORE_MESSAGE_TEXT is off, which then matches on
    time and direction alone)."""
    if m.channel != INSTAGRAM or m.msg_type == "reaction":
        return None
    if conn.execute("select 1 from messages where channel = %s and external_id = %s", (m.channel, m.external_id)).fetchone():
        return None  # seen before under this id: the usual upsert
    params = {"c": conversation_id, "d": m.direction, "x": m.external_id, "t": m.sent_at, "w": TWIN_SECONDS, "text": text}
    if raw_event_id is None:
        return SKIP if conn.execute(_TWIN + " limit 1", params).fetchone() else None
    twin = conn.execute(
        _TWIN + " and raw_event_id is null order by abs(extract(epoch from sent_at - %(t)s)), id limit 1", params
    ).fetchone()
    if twin is None:
        return None
    # The twin may be the AI's own reply (stored by replies.engine without a raw
    # event, under the id Instagram's send returned, which is not the echo's):
    # it stays the AI's, and a hand-over line stays one.
    conn.execute(
        "update messages set external_id = %s, raw_event_id = %s,"
        " msg_type = case when sent_via = 'api' then msg_type else %s end, text = coalesce(text, %s) where id = %s",
        (m.external_id, raw_event_id, m.msg_type, text, twin["id"]),
    )
    return MERGED


# -- tidying what is already stored -------------------------------------------------------------

_PAIRS = (
    "select distinct on (b.id) b.id, b.conversation_id from messages b"
    " join messages a on a.conversation_id = b.conversation_id and a.id <> b.id"
    "  and a.channel = 'instagram' and a.direction = b.direction and a.raw_event_id is not null"
    "  and a.msg_type <> 'reaction' and a.text is not distinct from b.text"
    "  and a.sent_at between b.sent_at - make_interval(secs => %(w)s) and b.sent_at + make_interval(secs => %(w)s)"
    " where b.channel = 'instagram' and b.raw_event_id is null and b.msg_type <> 'reaction'"
)
_LATE = (
    "select id, conversation_id from messages where channel = 'instagram' and raw_event_id is null"
    " and origin = 'live' and received_at - sent_at > %(late)s and not (id = any(%(dupes)s::bigint[]))"
)


def tidy(conn: psycopg.Connection, hours, apply: bool = False) -> dict[str, int]:
    """Count (and with ``apply``, fix) what the poll stored twice or late.
    Returns counts only."""
    from . import store

    with conn.transaction():
        dupes = conn.execute(_PAIRS, {"w": TWIN_SECONDS}).fetchall()
        late = conn.execute(_LATE, {"late": LATE_PULL, "dupes": [r["id"] for r in dupes]}).fetchall()
        chats = {r["conversation_id"] for r in dupes} | {r["conversation_id"] for r in late}
        if apply:
            conn.execute("delete from messages where id = any(%s::bigint[])", ([r["id"] for r in dupes],))
            conn.execute("update messages set origin = 'history' where id = any(%s::bigint[])", ([r["id"] for r in late],))
            for conversation_id in sorted(chats):
                store.recompute(conn, conversation_id, hours)
    return {
        "poll_copies": len(dupes),
        "poll_copy_chats": len({r["conversation_id"] for r in dupes}),
        "late_pulls": len(late),
        "late_pull_chats": len({r["conversation_id"] for r in late}),
        "chats": len(chats),
    }


def main(argv: list[str] | None = None) -> None:
    from . import shop_settings
    from .config import Settings, load_dotenv
    from .db import connect

    parser = argparse.ArgumentParser(description="Remove Instagram messages the inbox poll stored twice.")
    parser.add_argument("--apply", action="store_true", help="change the database (without it, only count)")
    args = parser.parse_args(argv)
    load_dotenv()
    settings = Settings.from_env()
    with connect(settings.database_url) as conn:
        hours = shop_settings.effective(conn, settings).hours
        n = tidy(conn, hours, apply=args.apply)
    done = "Removed" if args.apply else "Would remove"
    marked = "Marked" if args.apply else "Would mark"
    print(f"{done} {n['poll_copies']} poll copies of Instagram messages, in {n['poll_copy_chats']} chats.")
    print(f"{marked} {n['late_pulls']} older thread messages the poll took in as new as history, in {n['late_pull_chats']} chats.")
    print(f"{'Recounted' if args.apply else 'Would recount'} the waits of {n['chats']} chats.")
    if not args.apply:
        print("Nothing was changed. Run again with --apply to make these changes.")


if __name__ == "__main__":
    main()
