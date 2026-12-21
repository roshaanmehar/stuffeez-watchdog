import json
from datetime import datetime, timezone
from pathlib import Path

from chatwatch.normalise import instagram, whatsapp_meta, whatsapp_ycloud
from chatwatch.waits import INBOUND, OUTBOUND, TimelineMessage, derive_waits

FIX = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


# -- WhatsApp, Cloud API format (360dialog / Meta) ---------------------------


def test_meta_inbound_messages():
    b = whatsapp_meta.normalise(load("wa_meta_inbound.json"))
    assert [m.external_id for m in b.messages] == ["wamid.IN-0001", "wamid.IN-0002"]
    m1, m2 = b.messages
    assert m1.direction == INBOUND and m1.channel == "whatsapp"
    assert m1.business_id == "923000000001"  # the shop's number, not the provider's id
    assert m1.customer_id == "923001234567" and m1.customer_name == "Ayesha"
    assert m1.customer_user_id == "PK.13491208655302741918"
    assert m1.sent_at == utc(2026, 12, 21, 5, 0)
    assert m1.text.startswith("Assalam")
    assert m2.msg_type == "image" and m2.text == "yeh wala"
    assert (m2.media_id, m2.media_mime, m2.reply_to_id) == ("media-777", "image/jpeg", "wamid.OLD")
    # The second message's contact entry is shared through wa_id.
    assert m2.customer_user_id == "PK.13491208655302741918"


def test_meta_echo_is_outbound_to_the_customer():
    (m,) = whatsapp_meta.normalise(load("wa_meta_echo.json")).messages
    assert m.direction == OUTBOUND
    assert m.customer_id == "923001234567"
    assert m.customer_user_id == "PK.13491208655302741918"
    assert m.sent_at == utc(2026, 12, 21, 5, 3)


def test_meta_inbound_then_echo_is_a_three_minute_response():
    msgs = whatsapp_meta.normalise(load("wa_meta_inbound.json")).messages
    msgs += whatsapp_meta.normalise(load("wa_meta_echo.json")).messages
    (w,) = derive_waits(TimelineMessage(m.external_id, m.direction, m.sent_at, m.msg_type) for m in msgs)
    assert w.response_seconds == 180 and w.inbound_count == 2


def test_meta_history_directions_and_progress():
    b = whatsapp_meta.normalise(load("wa_meta_history.json"))
    assert [(m.external_id, m.direction) for m in b.messages] == [
        ("wamid.H-1", INBOUND),
        ("wamid.H-2", INBOUND),
        ("wamid.H-3", OUTBOUND),
        ("wamid.H-4", INBOUND),
    ]
    assert all(m.origin == "history" and m.customer_id == "923007654321" for m in b.messages)
    assert b.messages[1].msg_type == "media_placeholder"
    assert [e.kind for e in b.account_events] == ["HISTORY_PROGRESS"]
    assert b.account_events[0].detail["progress"] == 55
    waits = derive_waits(TimelineMessage(m.external_id, m.direction, m.sent_at, m.msg_type, m.origin) for m in b.messages)
    assert waits[0].response_seconds == 720 and waits[0].origin == "history"
    assert waits[1].is_open  # "Shukriya" was never answered


def test_meta_history_media_follow_up_is_history():
    payload = load("wa_meta_inbound.json")
    payload["entry"][0]["changes"][0]["field"] = "history"
    b = whatsapp_meta.normalise(payload)
    assert len(b.messages) == 2 and all(m.origin == "history" for m in b.messages)


def test_meta_contacts_disconnect_declined_history_and_statuses():
    b = whatsapp_meta.normalise(load("wa_meta_lifecycle.json"))
    assert [(c.customer_id, c.display_name) for c in b.contacts] == [
        ("923001234567", "Ayesha (Gulberg)"),
        ("923009999999", None),
    ]
    kinds = {e.kind: e for e in b.account_events}
    assert kinds["PARTNER_REMOVED"].urgent
    assert kinds["PARTNER_REMOVED"].detail["disconnection_info"]["reason"] == "PRIMARY_INACTIVITY"
    assert kinds["HISTORY_DECLINED"].urgent
    assert b.messages == []
    assert b.ignored == 1  # the delivery status


def test_meta_username_only_customer_keys_on_bsuid():
    payload = load("wa_meta_echo.json")
    echo = payload["entry"][0]["changes"][0]["value"]["message_echoes"][0]
    del echo["to"]
    (m,) = whatsapp_meta.normalise(payload).messages
    assert m.customer_id == "u:PK.13491208655302741918" and m.customer_phone is None


def test_meta_partner_envelope_and_sandbox_shapes():
    value = load("wa_meta_inbound.json")["entry"][0]["changes"][0]["value"]
    partner = {"id": "evt", "event": "messages", "data": value}
    assert len(whatsapp_meta.normalise(partner).messages) == 2
    sandbox = {"messages": value["messages"], "contacts": value["contacts"]}
    b = whatsapp_meta.normalise(sandbox, business_numbers=("923000000001",))
    assert len(b.messages) == 2 and b.messages[0].business_id == "923000000001"


def test_meta_garbage_is_ignored_not_fatal():
    assert whatsapp_meta.normalise({}).messages == []
    b = whatsapp_meta.normalise({"entry": [{"changes": [{"field": "messages", "value": {"messages": [{"type": "text"}]}}]}]})
    assert b.messages == [] and b.ignored == 1


# -- WhatsApp, YCloud format -------------------------------------------------


def test_ycloud_inbound_echo_history_and_account():
    events = load("wa_ycloud_events.json")
    batches = [whatsapp_ycloud.normalise(e, business_numbers=("923000000001",)) for e in events]
    msgs = [m for b in batches for m in b.messages]
    assert [(m.external_id, m.direction, m.origin) for m in msgs] == [
        ("wamid.YC-IN-1", INBOUND, "live"),
        ("wamid.YC-OUT-1", OUTBOUND, "live"),
        ("wamid.YC-H-1", INBOUND, "history"),
        ("wamid.YC-H-2", OUTBOUND, "history"),
    ]
    assert msgs[0].customer_id == "923001234567" and msgs[0].business_id == "923000000001"
    assert msgs[0].customer_name == "Ayesha" and msgs[0].sent_at == utc(2026, 12, 21, 5, 0)
    assert msgs[1].customer_id == "923001234567"
    progress = [e for b in batches for e in b.account_events if e.kind == "HISTORY_PROGRESS"]
    assert [e.detail["progress"] for e in progress] == [100]  # only the progress-only event
    (removed,) = [e for b in batches for e in b.account_events if e.kind == "PARTNER_REMOVED"]
    assert removed.urgent


def test_ycloud_keeps_the_signed_media_link():
    link = "https://api.ycloud.com/v2/whatsapp/media/download/123?sig=abc&payload=xyz"
    event = {
        "type": "whatsapp.inbound_message.received",
        "whatsappInboundMessage": {
            "wamid": "wamid.PIC", "from": "+923001234567", "to": "+923000000001",
            "sendTime": "2026-12-21T05:00:00.000Z", "type": "audio",
            "audio": {"id": "123", "mime_type": "audio/ogg; codecs=opus", "link": link},
        },
    }
    (m,) = whatsapp_ycloud.normalise(event, business_numbers=("923000000001",)).messages
    assert (m.msg_type, m.media_id, m.media_url) == ("audio", "123", link)


def test_ycloud_unknown_event_is_ignored():
    assert whatsapp_ycloud.normalise({"type": "whatsapp.message.updated"}).ignored == 1


# -- Instagram ---------------------------------------------------------------


def test_instagram_inbound_echo_reaction_seen_self():
    b = instagram.normalise(load("ig_events.json"))
    got = [(m.external_id, m.direction, m.msg_type, m.customer_id) for m in b.messages]
    assert got[:3] == [
        ("aWdfZAG1-IN-1", INBOUND, "text", "IGSID-555"),
        ("aWdfZAG1-IN-2", INBOUND, "image", "IGSID-555"),
        ("aWdfZAG1-OUT-1", OUTBOUND, "text", "IGSID-555"),
    ]
    assert got[3][1:3] == (INBOUND, "reaction")
    assert len(b.messages) == 4
    assert b.ignored == 2  # messaging_seen and the account messaging itself
    assert b.messages[0].sent_at == utc(2026, 12, 21, 5, 0)
    assert all(m.business_id == "17841400000000001" for m in b.messages)
    (w,) = derive_waits(TimelineMessage(m.external_id, m.direction, m.sent_at, m.msg_type) for m in b.messages)
    assert w.response_seconds == 240  # the customer's heart reaction opens nothing


def test_instagram_unsend_opens_nothing():
    payload = load("ig_events.json")
    payload["entry"][0]["messaging"] = [payload["entry"][0]["messaging"][0]]
    payload["entry"][0]["messaging"][0]["message"]["is_deleted"] = True
    (m,) = instagram.normalise(payload).messages
    assert m.msg_type == "deleted"
    assert derive_waits([TimelineMessage(m.external_id, m.direction, m.sent_at, m.msg_type)]) == []
