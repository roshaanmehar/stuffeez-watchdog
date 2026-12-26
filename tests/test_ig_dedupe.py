"""One Instagram message is stored once, whichever of the webhook and the inbox
poll brings it first, and the clean-up removes what the poll stored twice."""

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from chatwatch import ig_dedupe, instagram_api, store

pytestmark = pytest.mark.db

FIX = Path(__file__).parent / "fixtures"
ACCOUNT = "17841400000000001"
T0 = datetime(2026, 12, 21, 5, 0, tzinfo=timezone.utc)  # the fixture's first message, Monday 10:00 in Lahore


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S+0000")  # how the Graph API writes times


# The same chat as tests/fixtures/ig_events.json, as the Conversations API
# lists it: other ids, whole seconds, attachments without their kind, and an
# older message from two days before.
API = {
    "data": [{
        "id": "conv-1",
        "updated_time": iso(T0 + timedelta(minutes=4)),
        "messages": {"data": [
            {"id": "API-OUT-1", "created_time": iso(T0 + timedelta(seconds=240)), "message": "Yes! Rs 2,450",
             "from": {"id": ACCOUNT, "username": "stuffeez"}, "to": {"data": [{"id": "IGSID-555"}]}},
            {"id": "API-IN-2", "created_time": iso(T0 + timedelta(seconds=30)), "message": "",
             "from": {"id": "IGSID-555", "username": "ayesha"}, "to": {"data": [{"id": ACCOUNT}]}},
            {"id": "API-IN-1", "created_time": iso(T0), "message": "Is this in stock?",
             "from": {"id": "IGSID-555", "username": "ayesha"}, "to": {"data": [{"id": ACCOUNT}]}},
            {"id": "API-OLD", "created_time": iso(T0 - timedelta(days=2)), "message": "Do you deliver to Multan?",
             "from": {"id": "IGSID-555", "username": "ayesha"}, "to": {"data": [{"id": ACCOUNT}]}},
        ]},
    }]
}


@pytest.fixture
def s(settings):
    return replace(settings, ig_account_id=ACCOUNT, ig_access_token="ig-token", ig_graph_base="https://graph.facebook.com")


def webhook(db, s):
    store.insert_raw_event(db, "instagram", "instagram", json.loads((FIX / "ig_events.json").read_text(encoding="utf-8")))
    while store.process_next(db, s):
        pass


def poll(db, s, now=T0 + timedelta(minutes=5), last_run=T0 - timedelta(minutes=1)):
    store.kv_set(db, instagram_api.POLL_KEY, last_run.isoformat())
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=API)))
    instagram_api.poll_conversations(db, s, now, client)


def messages(db):
    return db.execute(
        "select external_id, direction, msg_type, text, raw_event_id is not null as from_webhook"
        " from messages where msg_type <> 'reaction' order by sent_at, id"
    ).fetchall()


def test_the_webhook_first_then_the_poll_stores_each_message_once(db, s):
    webhook(db, s)
    before = messages(db)
    poll(db, s)
    assert messages(db) == before
    assert [m["external_id"] for m in before] == ["aWdfZAG1-IN-1", "aWdfZAG1-IN-2", "aWdfZAG1-OUT-1"]


def test_the_poll_first_then_the_webhook_keeps_the_webhook_copy(db, s):
    poll(db, s)
    assert [m["external_id"] for m in messages(db)] == ["API-IN-1", "API-IN-2", "API-OUT-1"]
    webhook(db, s)
    rows = messages(db)
    assert [m["external_id"] for m in rows] == ["aWdfZAG1-IN-1", "aWdfZAG1-IN-2", "aWdfZAG1-OUT-1"]
    assert all(m["from_webhook"] for m in rows)
    assert rows[1]["msg_type"] == "image"  # the webhook knows what the attachment was
    w = db.execute("select count(*) as n, bool_and(answered_at is not null) as answered from waits").fetchone()
    assert (w["n"], w["answered"]) == (1, True)


def test_the_poll_leaves_a_threads_older_messages_alone(db, s):
    poll(db, s)
    assert "API-OLD" not in [m["external_id"] for m in messages(db)]
    poll(db, s)  # and a second run adds nothing
    assert len(messages(db)) == 3


def test_a_reply_with_the_same_words_is_not_taken_for_the_customers_message(db, s):
    webhook(db, s)
    api = json.loads(json.dumps(API))
    api["data"][0]["messages"]["data"] = [
        {"id": "API-ECHO", "created_time": iso(T0), "message": "Is this in stock?",
         "from": {"id": ACCOUNT}, "to": {"data": [{"id": "IGSID-555"}]}},
    ]
    store.kv_set(db, instagram_api.POLL_KEY, (T0 - timedelta(minutes=1)).isoformat())
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=api)))
    instagram_api.poll_conversations(db, s, T0 + timedelta(minutes=5), client)
    assert "API-ECHO" in [m["external_id"] for m in messages(db)]


def test_the_clean_up_counts_first_then_removes_poll_copies_and_marks_late_pulls(db, s):
    webhook(db, s)
    conv = db.execute("select id from conversations").fetchone()["id"]
    # What the poll stored before this fix: copies of two messages, and an old
    # question and its answer stored days after they were sent.
    for ext, direction, sent, text in (
        ("API-IN-1", "in", T0, "Is this in stock?"),
        ("API-OUT-1", "out", T0 + timedelta(seconds=240), "Yes! Rs 2,450"),
        ("API-OLD", "in", T0 - timedelta(days=2), "Do you deliver to Multan?"),
        ("API-OLD-REPLY", "out", T0 - timedelta(days=2) + timedelta(minutes=5), "Yes, in 3 days"),
    ):
        db.execute(
            "insert into messages (conversation_id, channel, external_id, direction, sent_at, msg_type, text, origin, received_at)"
            " values (%s, 'instagram', %s, %s, %s, 'text', %s, 'live', %s)",
            (conv, ext, direction, sent, text, T0 + timedelta(minutes=5)),
        )
    store.recompute(db, conv, s.hours)
    first_live = "select min(started_at) as at from waits where origin = 'live'"
    assert db.execute(first_live).fetchone()["at"] == T0 - timedelta(days=2)  # it looked like a two-day wait

    counted = ig_dedupe.tidy(db, s.hours)
    assert counted == {"poll_copies": 2, "poll_copy_chats": 1, "late_pulls": 2, "late_pull_chats": 1, "chats": 1}
    assert len(messages(db)) == 7  # counting changed nothing

    assert ig_dedupe.tidy(db, s.hours, apply=True) == counted
    rows = db.execute("select external_id, origin from messages where msg_type <> 'reaction' order by sent_at").fetchall()
    assert [(r["external_id"], r["origin"]) for r in rows] == [
        ("API-OLD", "history"), ("API-OLD-REPLY", "history"), ("aWdfZAG1-IN-1", "live"), ("aWdfZAG1-IN-2", "live"), ("aWdfZAG1-OUT-1", "live"),
    ]
    assert db.execute(first_live).fetchone()["at"] == T0
    assert ig_dedupe.tidy(db, s.hours) == {"poll_copies": 0, "poll_copy_chats": 0, "late_pulls": 0, "late_pull_chats": 0, "chats": 0}


def test_the_clean_up_command_prints_counts_only(db, s, env, capsys):
    webhook(db, s)
    ig_dedupe.main([])
    out = capsys.readouterr().out
    assert "Would remove 0 poll copies" in out and "Nothing was changed" in out
    assert "stock" not in out
