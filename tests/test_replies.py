"""AI replies: the rules (decide) driven directly, and the engine against the
test database with OpenAI, Texnity and Instagram replaced by fakes, so the
suite never calls out and never sends."""

from datetime import datetime, timedelta, timezone

import pytest

from chatwatch import store
from chatwatch.models import NormalisedBatch, NormalisedMessage
from chatwatch.replies import decide, engine, openai_api, send
from chatwatch.replies import settings as ai_settings
from chatwatch.replies.settings import Keys

UTC = timezone.utc
T0 = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)


def msg(direction, seconds, text="hi", msg_type="text", via=None):
    return decide.Msg(direction, T0 + timedelta(seconds=seconds), msg_type, text, via)


# -- the rules -------------------------------------------------------------------------------------


def test_a_turn_is_what_the_customer_wrote_since_the_shop_last_did():
    msgs = [msg("in", 0, "q1"), msg("out", 10, "a1"), msg("in", 20, "hello"), msg("in", 25, "price?"),
            msg("in", 30, "👍", "reaction")]
    assert [m.text for m in decide.turn(msgs)] == ["hello", "price?"]
    assert decide.turn([msg("in", 0), msg("out", 5)]) == []
    # an order confirmation does not end a turn
    assert [m.text for m in decide.turn([msg("in", 0, "q"), msg("out", 5, "Order confirmed", "automated")])] == ["q"]


def test_who_counts_as_staff():
    assert decide.is_staff(msg("out", 0))
    assert not decide.is_staff(msg("out", 0, via="api"))
    for t in ("automated", "ai_handover", "dismissed", "reaction"):
        assert not decide.is_staff(msg("out", 0, msg_type=t))
    assert not decide.is_staff(msg("in", 0))


def test_a_chat_is_with_staff_until_done_or_the_hold_runs_out():
    hold = 8
    assert decide.with_staff(None, None, None, T0, hold) is None
    assert decide.with_staff(T0, None, None, T0 + timedelta(hours=1), hold) == T0 + timedelta(hours=8)
    assert decide.with_staff(T0, None, None, T0 + timedelta(hours=8, seconds=1), hold) is None
    assert decide.with_staff(T0, T0 + timedelta(minutes=5), None, T0 + timedelta(hours=1), hold) is None  # marked done
    # a staff reply after it was marked done holds it again
    staff = T0 + timedelta(minutes=10)
    assert decide.with_staff(T0, T0 + timedelta(minutes=5), staff, T0 + timedelta(hours=1), hold) == staff + timedelta(hours=8)


def test_what_each_kind_of_message_gets():
    a = decide.action_for
    assert a("collaboration", shop_wrote_recently=False, last_ai_action=None) == decide.HANDOVER
    assert a("complaint", shop_wrote_recently=False, last_ai_action=None) == decide.HANDOVER
    assert a("human", shop_wrote_recently=False, last_ai_action=None) == decide.HANDOVER
    assert a("spam", shop_wrote_recently=False, last_ai_action=None) == decide.SKIP
    assert a("greeting", shop_wrote_recently=False, last_ai_action=None) == decide.GREET
    assert a("greeting", shop_wrote_recently=True, last_ai_action=None) == decide.REPLY  # "hi?" is a nudge
    assert a("question", shop_wrote_recently=False, last_ai_action=None) == decide.REPLY
    assert a("closing", shop_wrote_recently=True, last_ai_action=decide.REPLY) == decide.CLOSE
    assert a("closing", shop_wrote_recently=True, last_ai_action=decide.CLOSE) == decide.QUIET  # no loop
    assert a("closing", shop_wrote_recently=True, last_ai_action=decide.QUIET) == decide.QUIET


def test_languages_and_lines():
    assert decide.script_language("کیا یہ دستیاب ہے؟", "english") == "urdu"
    assert decide.script_language("kya ye available hai", "urdu") == "roman_urdu"
    assert decide.script_language("is it available", "english") == "english"
    for action in (decide.GREET, decide.HANDOVER, decide.CLOSE):
        for lang in decide.LANGUAGES:
            line = decide.line(action, lang)
            assert line and "AI" not in line and "bot" not in line.lower()
    assert "staff member" in decide.line(decide.HANDOVER, "english")


def test_due_after_the_wait_and_not_once_stale():
    assert not decide.is_due(T0, T0 + timedelta(seconds=29), 30)
    assert decide.is_due(T0, T0 + timedelta(seconds=30), 30)
    assert not decide.is_due(T0, T0 + timedelta(minutes=11), 30)


def test_pictures_alone_are_unreadable():
    assert decide.unreadable([msg("in", 0, None, "image"), msg("in", 1, None, "audio")])
    assert not decide.unreadable([msg("in", 0, None, "image"), msg("in", 1, "this one in red?")])


def test_money():
    assert decide.ai_cost("gpt-5.4-nano", 1_000_000, 0, 0) == pytest.approx(0.20)
    assert decide.ai_cost("gpt-5.4-mini-2026-03-17", 1_000_000, 1_000_000, 1_000_000) == pytest.approx(0.075 + 4.50)
    assert decide.ai_cost("something-new", 1_000_000, 0, 0) == pytest.approx(0.75)
    mid = datetime(2026, 12, 16, 19, 0, tzinfo=UTC)  # 17 Dec 00:00 in Karachi: 16 days gone of 31
    assert decide.projected(16.0, mid, "Asia/Karachi") == pytest.approx(31.0)


# -- the engine ----------------------------------------------------------------------------------------

KEYS = Keys(openai_api_key="sk-test", texnity_api_key="tx-test", shopify_shop_domain="", shopify_client_id="",
            shopify_client_secret="", shopify_api_version="2026-10", classify_model="gpt-5.4-nano",
            reply_model="gpt-5.4-mini", whatsapp_reply_usd=0.015)


class Fakes:
    def __init__(self, monkeypatch):
        self.category, self.language = "question", "english"
        self.reply = {"action": "reply", "text": "Yes, it is in stock for Rs 2,499.", "reason": "found it"}
        self.sent: list[tuple[str, str, str]] = []
        self.send_ok = True
        self.during_reply = None  # something to do while the model "thinks"
        self.n = 0
        monkeypatch.setattr(openai_api, "respond", self.respond)
        monkeypatch.setattr(send, "whatsapp", self.whatsapp)
        monkeypatch.setattr(send, "instagram", self.instagram)

    def respond(self, client, key, model, instructions, text, schema, usage, **kw):
        usage.add({"input_tokens": 1000, "output_tokens": 100})
        if schema["title"] == "turn":
            return {"category": self.category, "language": self.language}
        if self.during_reply:
            self.during_reply()
        return self.reply

    def whatsapp(self, client, key, phone, text):
        if not self.send_ok:
            return False, None, "Texnity HTTP 403: No active service window."
        self.n += 1
        self.sent.append(("whatsapp", phone, text))
        return True, f"wamid.AI{self.n}", None

    def instagram(self, client, base, version, account, token, recipient, text):
        self.n += 1
        self.sent.append(("instagram", recipient, text))
        return True, f"bmV3X2lnX2RtX{self.n}", None


@pytest.fixture
def fakes(monkeypatch):
    return Fakes(monkeypatch)


def switch(db, **kw):
    ai_settings.save(db, kw, "user_boss")


def customer(db, settings, seconds_ago, text="Do you have the blue hoodie?", phone="923001234567", channel="whatsapp",
             msg_type="text", ext=None):
    now = store.utcnow()
    m = NormalisedMessage(
        channel=channel, business_id="923000000001" if channel == "whatsapp" else "17841400000000",
        customer_id=phone, external_id=ext or f"in-{phone}-{seconds_ago}-{(text or '')[:8]}", direction="in",
        sent_at=now - timedelta(seconds=seconds_ago), msg_type=msg_type, text=text,
        customer_phone=phone if channel == "whatsapp" else None)
    store.apply_batch(db, NormalisedBatch(messages=[m]), None, settings)
    return db.execute("select id from conversations where customer_id = %s", (phone,)).fetchone()["id"]


def staff(db, settings, seconds_ago, phone="923001234567", text="On my way to check", ext=None, channel="whatsapp"):
    now = store.utcnow()
    m = NormalisedMessage(channel=channel, business_id="923000000001" if channel == "whatsapp" else "17841400000000",
                          customer_id=phone, external_id=ext or f"out-{phone}-{seconds_ago}", direction="out",
                          sent_at=now - timedelta(seconds=seconds_ago), msg_type="text", text=text,
                          customer_phone=phone if channel == "whatsapp" else None)
    store.apply_batch(db, NormalisedBatch(messages=[m]), None, settings)


def run(db, settings):
    return engine.run_due(db, settings, keys=KEYS, client=object())


def ai_sent_at(db, seconds_ago):
    """Stamp the AI's messages so many seconds ago: the suite writes the
    customer's next message in the past, which must come after them."""
    db.execute("update messages set sent_at = now() - make_interval(secs => %s) where sent_via = 'api'", (seconds_ago,))


def state(db, conv):
    return db.execute("select state from conversations where id = %s", (conv,)).fetchone()["state"]


def last_run(db):
    return db.execute("select * from ai_runs order by id desc limit 1").fetchone()


pytestmark_db = pytest.mark.db


@pytest.mark.db
def test_off_does_nothing(db, settings, fakes):
    customer(db, settings, 40)
    assert run(db, settings) == {}
    assert db.execute("select count(*) as n from ai_runs").fetchone()["n"] == 0


@pytest.mark.db
def test_trial_writes_the_reply_and_sends_nothing(db, settings, fakes):
    switch(db, mode_whatsapp="trial")
    conv = customer(db, settings, 40)
    assert run(db, settings) == {"reply": 1}
    r = last_run(db)
    assert (r["mode"], r["category"], r["action"], r["send_status"]) == ("trial", "question", "reply", "trial")
    assert r["reply_text"] == fakes.reply["text"] and float(r["ai_usd"]) > 0
    assert fakes.sent == [] and state(db, conv) == "waiting"  # staff are still alerted as before
    assert run(db, settings) == {}  # the same turn is looked at once


@pytest.mark.db
def test_not_before_the_wait_and_not_once_stale(db, settings, fakes):
    switch(db, mode_whatsapp="live")
    customer(db, settings, 10)
    assert run(db, settings) == {}
    customer(db, settings, 11 * 60, phone="923009999999")
    assert run(db, settings) == {}
    assert fakes.sent == []


@pytest.mark.db
def test_live_answers_and_the_answer_ends_the_wait_as_the_ais(db, settings, fakes):
    switch(db, mode_whatsapp="live")
    conv = customer(db, settings, 40)
    assert run(db, settings) == {"reply": 1}
    assert fakes.sent == [("whatsapp", "923001234567", fakes.reply["text"])]
    m = db.execute("select * from messages where direction = 'out'").fetchone()
    assert (m["sent_via"], m["msg_type"], m["external_id"]) == ("api", "text", "wamid.AI1")
    assert state(db, conv) == "answered"
    r = last_run(db)
    assert (r["send_status"], float(r["send_usd"]), r["sent_external_id"]) == ("sent", 0.015, "wamid.AI1")


@pytest.mark.db
def test_texnitys_echo_of_the_ais_message_stays_the_ais(db, settings, fakes):
    switch(db, mode_whatsapp="live")
    conv = customer(db, settings, 40)
    run(db, settings)
    staff(db, settings, 0, ext="wamid.AI1", text=fakes.reply["text"])  # the echo, as Texnity's message.sent
    rows = db.execute("select sent_via from messages where direction = 'out'").fetchall()
    assert [r["sent_via"] for r in rows] == ["api"]
    customer(db, settings, -40, text="And in red?")  # stamped "40 seconds from now"...
    # ...so it is not due yet; nothing is held either: the AI's echo is not staff
    msgs = engine.chat_messages(db, conv)
    assert engine.staff_until(db, conv, msgs, store.utcnow(), 8) is None


@pytest.mark.db
def test_a_greeting_gets_the_greeting_line(db, settings, fakes):
    switch(db, mode_whatsapp="live")
    fakes.category, fakes.language = "greeting", "roman_urdu"
    customer(db, settings, 40, text="aoa")
    assert run(db, settings) == {"greet": 1}
    assert fakes.sent[0][2] == decide.line(decide.GREET, "roman_urdu")


@pytest.mark.db
def test_a_collaboration_is_handed_over_and_staff_are_still_alerted(db, settings, fakes):
    switch(db, mode_whatsapp="live")
    fakes.category = "collaboration"
    conv = customer(db, settings, 40, text="Hi, I'm a creator, collab?")
    assert run(db, settings) == {"handover": 1}
    assert fakes.sent[0][2] == decide.line(decide.HANDOVER, "english")
    m = db.execute("select * from messages where direction = 'out'").fetchone()
    assert (m["msg_type"], m["sent_via"]) == ("ai_handover", "api")
    assert state(db, conv) == "waiting"  # the hand-over line answers nothing
    assert db.execute("select handover_at from ai_chat_state").fetchone()["handover_at"] is not None
    # the customer writes again: the chat is with staff, the AI stays out
    ai_sent_at(db, 38)
    fakes.category = "question"
    customer(db, settings, 35, text="Hello?")
    assert run(db, settings) == {"skip": 1}
    assert len(fakes.sent) == 1


@pytest.mark.db
def test_marked_done_goes_back_to_the_ai(db, settings, fakes, env, fake_clerk):
    from fastapi.testclient import TestClient

    from chatwatch import web
    from chatwatch.clerk_auth import ClerkVerifier
    from chatwatch.config import Settings

    from .conftest import APP_ORIGIN, FAKE_PK

    switch(db, mode_whatsapp="live")
    fakes.category = "complaint"
    conv = customer(db, settings, 200, text="My order is late")
    run(db, settings)
    ai_sent_at(db, 190)
    web.SETTINGS = Settings.from_env()
    web._verifier = ClerkVerifier(FAKE_PK, (APP_ORIGIN,), jwks_client=fake_clerk)
    with TestClient(web.app) as client:
        boss = fake_clerk.auth("user_boss")
        client.get("/api/me", headers=boss)  # the bootstrap manager signs in once
        listed = client.get("/api/ai/with-staff", headers=boss).json()
        assert [c["id"] for c in listed["chats"]] == [conv] and listed["chats"][0]["handed_over"]
        assert client.post(f"/api/ai/chats/{conv}/done", headers=boss).json() == {"ok": True}
        assert client.get("/api/ai/with-staff", headers=boss).json()["chats"] == []
    fakes.category = "question"
    customer(db, settings, 40, text="Any update?")
    assert run(db, settings) == {"reply": 1}


@pytest.mark.db
def test_a_staff_reply_holds_the_chat_for_the_hold(db, settings, fakes):
    switch(db, mode_whatsapp="live", staff_hold_hours=8)
    customer(db, settings, 3 * 3600)
    staff(db, settings, 3 * 3600 - 60)
    customer(db, settings, 40, text="One more question")
    assert run(db, settings) == {"skip": 1}
    switch(db, staff_hold_hours=2)
    customer(db, settings, 35, text="Hello?")
    assert run(db, settings) == {"reply": 1}


@pytest.mark.db
def test_the_conversation_ends_on_the_shops_message_without_a_loop(db, settings, fakes):
    switch(db, mode_whatsapp="live")
    conv = customer(db, settings, 300, text="price?")
    assert run(db, settings) == {"reply": 1}
    ai_sent_at(db, 290)
    fakes.category = "closing"
    customer(db, settings, 60, text="ok thanks")
    assert run(db, settings) == {"close": 1}
    assert fakes.sent[-1][2] == decide.line(decide.CLOSE, "english")
    db.execute("update messages set sent_at = now() - interval '50 seconds' where sent_via = 'api' and sent_at > now() - interval '10 seconds'")
    customer(db, settings, 40, text="👍🏻")
    assert run(db, settings) == {"quiet": 1}
    assert len(fakes.sent) == 2 and state(db, conv) == "answered"  # closed without a message, so no alert


@pytest.mark.db
def test_a_newer_message_while_thinking_holds_the_send(db, settings, fakes):
    switch(db, mode_whatsapp="live")
    conv = customer(db, settings, 40)
    fakes.during_reply = lambda: customer(db, settings, 1, text="also in red?")
    assert run(db, settings) == {"superseded": 1}
    assert fakes.sent == [] and state(db, conv) == "waiting"


@pytest.mark.db
def test_the_monthly_limit_stops_it(db, settings, fakes):
    switch(db, mode_whatsapp="live", monthly_limit_usd=0)
    customer(db, settings, 40)
    assert run(db, settings) == {"budget": 1}
    assert fakes.sent == []


@pytest.mark.db
def test_a_refused_send_is_recorded_and_staff_are_still_alerted(db, settings, fakes):
    switch(db, mode_whatsapp="live")
    fakes.send_ok = False
    conv = customer(db, settings, 40)
    assert run(db, settings) == {"reply": 1}
    r = last_run(db)
    assert r["send_status"] == "failed" and "403" in r["send_error"] and float(r["send_usd"]) == 0
    assert state(db, conv) == "waiting"


@pytest.mark.db
def test_pictures_alone_go_to_staff(db, settings, fakes):
    switch(db, mode_whatsapp="live")
    customer(db, settings, 40, text=None, msg_type="audio")
    assert run(db, settings) == {"handover": 1}
    assert last_run(db)["category"] == "media"


@pytest.mark.db
def test_instagram_echo_under_another_id_stays_the_ais(db, settings, fakes):
    switch(db, mode_instagram="live")
    fakes.category = "collaboration"
    conv = customer(db, settings, 40, text="collab?", phone="17841499999", channel="instagram")
    assert run(db, settings) == {"handover": 1}
    # Instagram's echo carries another mid; the webhook copy merges into the AI's row
    now = store.utcnow()
    echo = NormalisedMessage(channel="instagram", business_id="17841400000000", customer_id="17841499999",
                             external_id="aWdfZAG1faXRlbTox", direction="out", sent_at=now, msg_type="text",
                             text=decide.line(decide.HANDOVER, "english"))
    raw = store.insert_raw_event(db, "instagram", "instagram", {"object": "instagram"})
    store.apply_batch(db, NormalisedBatch(messages=[echo]), raw, settings)
    rows = db.execute("select external_id, sent_via, msg_type from messages where direction = 'out'").fetchall()
    assert [(r["external_id"], r["sent_via"], r["msg_type"]) for r in rows] == [("aWdfZAG1faXRlbTox", "api", "ai_handover")]
    assert state(db, conv) == "waiting"


@pytest.mark.db
def test_the_reply_clock_is_set_by_a_new_message(db, settings, fakes):
    assert db.execute("select due_at from reply_clock").fetchone()["due_at"] is None
    switch(db, mode_whatsapp="trial", wait_seconds=30)
    customer(db, settings, 5)
    due = db.execute("select due_at from reply_clock").fetchone()["due_at"]
    assert due is not None and 20 <= (due - store.utcnow()).total_seconds() <= 30


@pytest.mark.db
def test_switch_values_are_checked(db):
    with pytest.raises(ai_settings.SwitchError):
        ai_settings.save(db, {"mode_whatsapp": "on"}, "user_boss")
    with pytest.raises(ai_settings.SwitchError):
        ai_settings.save(db, {"wait_seconds": 2}, "user_boss")
    with pytest.raises(ai_settings.SwitchError):
        ai_settings.save(db, {"api_key": "x"}, "user_boss")
    assert ai_settings.load(db).mode_whatsapp == "off"


@pytest.mark.db
def test_the_routes_are_guarded(db, env, fake_clerk, fakes):
    from fastapi.testclient import TestClient

    from chatwatch import web
    from chatwatch.clerk_auth import ClerkVerifier
    from chatwatch.config import Settings

    from .conftest import APP_ORIGIN, FAKE_PK

    env.setenv("ALERTS_POKE_SECRET", "poke-secret")
    web.SETTINGS = Settings.from_env()
    web._verifier = ClerkVerifier(FAKE_PK, (APP_ORIGIN,), jwks_client=fake_clerk)
    with TestClient(web.app) as client:
        assert client.post("/api/cron/replies").status_code == 401
        assert client.post("/api/cron/replies", headers={"Authorization": "Bearer nope"}).status_code == 401
        assert client.post("/api/cron/replies", headers={"Authorization": "Bearer poke-secret"}).json() == {"replies": {}}
        assert client.post("/api/cron/replies", headers={"Authorization": "Bearer cron-secret"}).status_code == 200
        assert client.get("/api/ai").status_code == 401
        boss = fake_clerk.auth("user_boss")
        client.get("/api/me", headers=boss)
        d = client.get("/api/ai", headers=boss).json()
        assert d["switches"]["mode_whatsapp"] == "off" and d["switches"]["shop_rules_default"] is True
        assert "Stuffeez" in d["switches"]["shop_rules"]
        assert client.post("/api/ai", headers=boss, json={"mode_whatsapp": "trial", "wait_seconds": 45}).json() == {"ok": True}
        assert client.post("/api/ai", headers=boss, json={"mode_whatsapp": "loud"}).status_code == 400
        d = client.get("/api/ai", headers=boss).json()
        assert (d["switches"]["mode_whatsapp"], d["switches"]["wait_seconds"]) == ("trial", 45)
        # saving the default rules unchanged keeps following the default
        client.post("/api/ai", headers=boss, json={"shop_rules": d["switches"]["shop_rules"]})
        assert client.get("/api/ai", headers=boss).json()["switches"]["shop_rules_default"] is True


@pytest.mark.db
def test_zero_days_keeps_messages_forever(db, settings):
    from dataclasses import replace

    customer(db, settings, 3 * 365 * 86400, text="an old question")
    later = store.utcnow() + timedelta(days=3650)
    kept = replace(settings, message_text_retention_days=0, message_retention_days=0)
    done = store.purge(db, kept, later)
    assert done["messages"] == 0 and done["message_text"] == 0
    assert db.execute("select text from messages").fetchone()["text"] == "an old question"
    assert store.purge(db, settings, later)["messages"] == 0  # forever is the default
    assert store.purge(db, replace(settings, message_retention_days=730), later)["messages"] == 1
