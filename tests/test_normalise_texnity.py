"""Texnity's events, in the shape measured on 2026-12-27 with made-up values:
what each becomes, and what they do to a customer's wait."""

import copy

import pytest

from chatwatch import store
from chatwatch.normalise import whatsapp_texnity as tx

RECEIVED = {
    "event": "message.received",
    "chat_id": 4512345,
    "contact": {"name": "Ali", "number": "923001234567"},
    "message": {
        "id": 15900001,
        "content": "Kya blue hoodie available hai?",
        "location": None,
        "created_at": "2026-12-27T23:23:46+05:00",
        "message_id": "wamid.IN1",
        "attachments": None,
        "reply_to_id": None,
        "sender_type": "contact",
    },
    "referral": None,
    "instance_id": 366,
}


def sent(wamid, at, sender="agent", content="Ji available hai", attachments=None):
    e = copy.deepcopy(RECEIVED)
    e["event"] = "message.sent"
    e["message"].update(message_id=wamid, created_at=at, sender_type=sender, content=content, attachments=attachments)
    return e


PICTURE = {"url": "https://storage.googleapis.com/bucket/2026/12/27/a.jpg?Expires=1&GoogleAccessId=x&Signature=y",
           "path": "2026/12/27/a.jpg", "type": "image/jpeg", "media_id": "1234567890123456", "original": None,
           "file_size": 52344, "mime_type": "image/jpeg", "original_name": None, "file_extension": "jpg"}


def test_a_customer_message():
    (m,) = tx.normalise(RECEIVED, ("923000000001",)).messages
    assert (m.channel, m.business_id, m.customer_id, m.customer_phone, m.customer_name) == (
        "whatsapp", "923000000001", "923001234567", "923001234567", "Ali")
    assert (m.direction, m.msg_type, m.text, m.external_id) == ("in", "text", "Kya blue hoodie available hai?", "wamid.IN1")
    assert m.sent_at.isoformat() == "2026-12-27T18:23:46+00:00"


def test_a_picture_from_the_phone_keeps_its_signed_link():
    (m,) = tx.normalise(sent("wamid.OUT1", "2026-12-27T23:27:05+05:00", content=None, attachments=PICTURE)).messages
    assert (m.direction, m.msg_type, m.text, m.media_mime, m.media_id) == ("out", "image", None, "image/jpeg", "1234567890123456")
    assert m.media_url.startswith("https://storage.googleapis.com/")
    assert m.business_id == "texnity:366"  # no shop number configured


@pytest.mark.parametrize("mime,kind", [("audio/ogg", "audio"), ("video/mp4", "video"), ("application/pdf", "document"),
                                       ("image/webp", "sticker")])
def test_attachment_kinds(mime, kind):
    e = copy.deepcopy(RECEIVED)
    e["message"]["attachments"] = {**PICTURE, "type": mime, "mime_type": mime}
    assert tx.normalise(e).messages[0].msg_type == kind


def test_a_machine_message_is_automated_and_a_person_is_not():
    assert tx.normalise(sent("wamid.A", "2026-12-27T23:30:00+05:00", sender="agent")).messages[0].msg_type == "text"
    for sender in ("bot", "system", "api", "campaign", ""):
        assert tx.normalise(sent("wamid.B", "2026-12-27T23:30:00+05:00", sender=sender)).messages[0].msg_type == "automated"


def test_receipts_and_broken_events_are_ignored():
    status = {"event": "message.status_updated", "wamid": "wamid.X", "status": "read", "chat_id": 1, "message_id": 2,
              "instance_id": 366}
    assert tx.normalise(status).ignored == 1 and not tx.normalise(status).messages
    no_number = copy.deepcopy(RECEIVED)
    no_number["contact"]["number"] = None
    assert tx.normalise(no_number).ignored == 1
    no_time = copy.deepcopy(RECEIVED)
    no_time["message"]["created_at"] = "yesterday"
    assert tx.normalise(no_time).ignored == 1
    assert tx.normalise({"event": "message.received", "message": "hi"}).ignored == 1


def test_texnitys_own_id_stands_in_when_there_is_no_wamid():
    e = copy.deepcopy(RECEIVED)
    e["message"]["message_id"] = None
    assert tx.normalise(e).messages[0].external_id == "texnity:15900001"


# -- through the store: waits ---------------------------------------------------------------


def apply(db, settings, body):
    event_id = store.insert_raw_event(db, "whatsapp", "texnity", body)
    assert store.process_next(db, settings, event_id=event_id)


def conversation(db):
    return db.execute("select * from conversations").fetchone()


@pytest.mark.db
def test_staff_answer_ends_the_wait_and_an_order_confirmation_does_not(db, settings):
    apply(db, settings, RECEIVED)
    assert conversation(db)["state"] == "waiting"
    apply(db, settings, sent("wamid.AUTO", "2026-12-27T23:24:00+05:00", sender="bot", content="Your order #1042 is confirmed"))
    assert conversation(db)["state"] == "waiting"
    apply(db, settings, sent("wamid.STAFF", "2026-12-27T23:25:00+05:00"))
    c = conversation(db)
    assert c["state"] == "answered"
    w = db.execute("select * from waits").fetchone()
    assert w["answer_message_id"] == "wamid.STAFF" and w["response_seconds"] == 74


@pytest.mark.db
def test_the_same_event_twice_is_one_message(db, settings):
    apply(db, settings, RECEIVED)
    apply(db, settings, RECEIVED)
    assert db.execute("select count(*) as n from messages").fetchone()["n"] == 1
