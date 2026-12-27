"""One run over the chats whose customer has stopped typing.

Called by the database's 10-second reply clock (POST /api/cron/replies) and,
as the fallback, by Vercel's minute tick. For each chat with an open wait on
a channel where the AI is on trial or live:

1. Find the turn (the customer's messages since the shop last wrote) and
   skip it until the customer has been quiet for the wait, or once it is
   over 10 minutes old (decide.MAX_AGE).
2. Claim it: one ai_runs row per (chat, turn), so two runs never answer the
   same turn.
3. Skip a chat that is with staff, or everything once the month's limit is
   spent.
4. Sort the turn with the cheap model; pick the action (decide.action_for);
   for a real reply, ask the reply model, which can search products and look
   up orders in Shopify.
5. Live: check again that the customer has not written more and staff have
   not answered meanwhile, then send, and store the sent message as the AI's
   (sent_via 'api'), which answers the wait like a staff reply. A hand-over
   message does not answer it (waits.NON_WAITING_TYPES), so the alerts go on.
   Trial: store what it would have done, send nothing.

Nothing here logs a message; ai_runs keeps the reply for the app.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import psycopg

from .. import instagram_api, store
from ..config import Settings
from . import decide, openai_api, send
from .settings import LIVE, OFF, TRIAL, Keys, Switches, load
from .shopify_api import Shopify, ShopifyError

log = logging.getLogger("chatwatch.replies")

DEFAULT_RULES = (Path(__file__).parent / "shop_rules.md").read_text(encoding="utf-8")
PER_RUN = 6
RUN_BUDGET_SECONDS = 40.0

CLASSIFY_SCHEMA = {
    "title": "turn",
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["category", "language"],
        "properties": {
            "category": {"type": "string", "enum": list(decide.CATEGORIES)},
            "language": {"type": "string", "enum": list(decide.LANGUAGES)},
        },
    },
}

CLASSIFY_INSTRUCTIONS = """You sort the messages customers send to Stuffeez, a Pakistani online shop, on WhatsApp and Instagram.
You get the recent chat and then the customer's new messages. Pick the one category that fits the NEW messages, read in the light of the chat:
- greeting: only a greeting or opener, no question yet ("hi", "hello", "salam", "aoa", "assalam o alaikum").
- question: anything the shop can answer or act on: products, prices, stock, sizes, colours, delivery, payment, how to order, an order's status, location, opening hours. Between greeting and question, choose question.
- closing: thanks, ok, done, bye, a thumbs-up, or anything that ends the conversation without a new question.
- collaboration: an influencer, creator, page, brand, agency, wholesaler or reseller proposing a collaboration, promotion, partnership, sponsorship or business deal.
- complaint: a problem with an order or product (late, damaged, wrong, missing), a refund, return, exchange or cancellation, a payment problem, or an upset customer.
- human: asks for a person, a manager, or a call.
- spam: nothing to do with the shop: wrong number, chain messages, adverts, links, nonsense.
language: how the customer writes: english, roman_urdu (Urdu in English letters, e.g. "kya ye available hai"), or urdu (Urdu script)."""

REPLY_SCHEMA = {
    "title": "reply",
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["action", "text", "reason"],
        "properties": {
            "action": {"type": "string", "enum": ["reply", "handover"]},
            "text": {"type": "string"},
            "reason": {"type": "string"},
        },
    },
}

REPLY_INSTRUCTIONS = """You write the shop's next message to a customer of Stuffeez (stuffeez.pk), a Pakistani online shop, on WhatsApp or Instagram. You write as the shop, "we".

How: like a friendly shop assistant on WhatsApp. Short: one to three sentences. Warm and polite. Plain text, no markdown, no long dashes, at most one emoji. When you recommend products, at most three, each with its link.
Language: exactly the language and script of the customer's latest messages: English, Roman Urdu (Urdu in English letters), or Urdu script.
Facts: use only the shop rules below, your lookups and the chat. Never guess or invent a price, stock, delivery date, order status, discount or policy.
Lookups: use search_products for any product, price, stock, size or colour question, with two to five keywords (try English words as well as the customer's). Use get_order when the customer gives an order number. Orders already found under the customer's WhatsApp number are listed in the message.
Hand over (action "handover", text empty) when: there is a complaint, a return, exchange, refund or cancellation, a problem with an order or a payment; a request for a discount, a bulk or custom order; a question the rules and lookups do not answer; an order that is under another number; or whenever you are not sure. Do not hand over a simple question you can answer.
Never say or hint that the reply is automated. Never share anything about another customer. Ask for nothing personal except an order number.
reason: one short sentence in English, for the shop's staff, on why you replied or handed over.

Shop rules:
"""

TOOLS = [
    {
        "type": "function",
        "name": "search_products",
        "description": "Search the shop's live products by keywords. Returns title, price range in PKR, whether it is in stock, its options and its link.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["query"],
            "properties": {"query": {"type": "string", "description": "Two to five keywords"}},
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "get_order",
        "description": "Look up one order by its order number, e.g. 1042. Describes it only if it is under this customer's number.",
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": ["order_number"],
            "properties": {"order_number": {"type": "string"}},
        },
        "strict": True,
    },
]


# -- reading the chat ---------------------------------------------------------------------------------


def chat_messages(conn: psycopg.Connection, conversation_id: int, limit: int = 40) -> list[decide.Msg]:
    rows = conn.execute(
        "select direction, sent_at, msg_type, text, sent_via from messages where conversation_id = %s"
        " order by sent_at desc, id desc limit %s",
        (conversation_id, limit),
    ).fetchall()
    return [decide.Msg(r["direction"], r["sent_at"], r["msg_type"], r["text"], r["sent_via"]) for r in reversed(rows)]


def staff_until(conn: psycopg.Connection, conversation_id: int, msgs: list[decide.Msg], now: datetime,
                hold_hours: float) -> datetime | None:
    state = conn.execute("select handover_at, done_at from ai_chat_state where conversation_id = %s",
                         (conversation_id,)).fetchone() or {}
    # An echo of the AI's own line stored as a shop message (one that missed
    # record_sent's matching) is not staff stepping in.
    ai_lines = {r["reply_text"] for r in conn.execute(
        "select reply_text from ai_runs where conversation_id = %s and send_status = 'sent' and created_at > %s",
        (conversation_id, now - timedelta(hours=hold_hours + 1)))}
    staff_at = max((m.sent_at for m in msgs if decide.is_staff(m) and m.text not in ai_lines), default=None)
    return decide.with_staff(state.get("handover_at"), state.get("done_at"), staff_at, now, hold_hours)


def month_spend(conn: psycopg.Connection, now: datetime, tz: str) -> float:
    row = conn.execute("select coalesce(sum(ai_usd + send_usd), 0) as usd from ai_runs where created_at >= %s",
                       (decide.month_start(now, tz),)).fetchone()
    return float(row["usd"])


# -- one turn ---------------------------------------------------------------------------------------


class Turn:
    """Everything one run decides about one turn, written to its ai_runs row."""

    def __init__(self, run_id: int, mode: str):
        self.run_id, self.mode = run_id, mode
        self.usage = openai_api.Usage()
        self.ai_usd = 0.0
        self.f: dict[str, Any] = {}

    def cost(self, model: str, before: tuple[int, int, int]) -> None:
        u = self.usage
        self.ai_usd += decide.ai_cost(model, u.tokens_in - before[0], u.tokens_cached - before[1], u.tokens_out - before[2])

    def snapshot(self) -> tuple[int, int, int]:
        return self.usage.tokens_in, self.usage.tokens_cached, self.usage.tokens_out

    def save(self, conn: psycopg.Connection) -> None:
        f = {**self.f, "tokens_in": self.usage.tokens_in, "tokens_cached": self.usage.tokens_cached,
             "tokens_out": self.usage.tokens_out, "ai_usd": round(self.ai_usd, 6)}
        cols = ", ".join(f"{k} = %s" for k in f)
        conn.execute(f"update ai_runs set {cols}, finished_at = now() where id = %s", (*f.values(), self.run_id))


def classify(client, keys: Keys, t: Turn, msgs, turn_msgs) -> tuple[str, str]:
    earlier = [m for m in msgs if m.sent_at < turn_msgs[0].sent_at]
    text = f"Chat so far:\n{decide.transcript(earlier, 12)}\n\nThe customer's new messages:\n" + \
        "\n".join(decide.words(m) for m in turn_msgs)
    before = t.snapshot()
    out = openai_api.respond(client, keys.openai_api_key, keys.classify_model, CLASSIFY_INSTRUCTIONS, text,
                             CLASSIFY_SCHEMA, t.usage, effort="low")
    t.cost(keys.classify_model, before)
    t.f["classify_model"] = keys.classify_model
    category = out.get("category") if out.get("category") in decide.CATEGORIES else "question"
    language = out.get("language") if out.get("language") in decide.LANGUAGES else "english"
    return category, language


def compose(client, keys: Keys, switches: Switches, t: Turn, channel: str, phone: str | None, msgs, turn_msgs,
            now: datetime, tz: str) -> tuple[str, str, str]:
    """The reply model's answer: (action, text, reason)."""
    shop = Shopify(keys, client) if keys.shopify_ready else None
    orders_note = ""
    if shop and channel == "whatsapp" and phone:
        try:
            found = shop.orders_for_phone(phone)
            orders_note = f"Orders under this customer's WhatsApp number (newest first): {found}" if found else \
                "No orders were found under this customer's WhatsApp number."
        except (ShopifyError, httpx.HTTPError) as exc:
            orders_note = "Orders could not be looked up just now."
            log.warning("shopify orders lookup failed: %s", exc)
    elif channel == "instagram":
        orders_note = "Instagram gives no phone number, so no order can be described here; hand over order questions."

    def on_tool(name: str, args: dict[str, Any]) -> Any:
        if shop is None:
            return {"error": "Shopify is not connected. Hand over."}
        if name == "search_products":
            return {"products": shop.search_products(str(args.get("query") or ""))}
        if name == "get_order":
            return shop.order_by_number(str(args.get("order_number") or ""), phone if channel == "whatsapp" else None)
        return {"error": "unknown lookup"}

    local = now.astimezone(ZoneInfo(tz))
    text = (f"Today is {local:%A %d %B %Y}, {local:%H:%M} in Pakistan. Channel: {channel.title()}.\n{orders_note}\n\n"
            f"Chat so far (oldest first):\n{decide.transcript([m for m in msgs if m.sent_at < turn_msgs[0].sent_at])}\n\n"
            f"The customer's new messages, to answer:\n" + "\n".join(decide.words(m) for m in turn_msgs))
    before = t.snapshot()
    out = openai_api.respond(client, keys.openai_api_key, keys.reply_model,
                             REPLY_INSTRUCTIONS + (switches.shop_rules.strip() or DEFAULT_RULES), text, REPLY_SCHEMA,
                             t.usage, tools=TOOLS, on_tool=on_tool, effort="low")
    t.cost(keys.reply_model, before)
    t.f["reply_model"] = keys.reply_model
    action = "handover" if out.get("action") != "reply" or not (out.get("text") or "").strip() else "reply"
    return action, (out.get("text") or "").strip()[:1500], (out.get("reason") or "").strip()[:300]


def record_sent(conn: psycopg.Connection, settings: Settings, conversation_id: int, channel: str, external_id: str,
                text: str, msg_type: str, now: datetime) -> None:
    """The AI's message. The provider's echo of it may already be stored, as a
    shop message: under the same id (Texnity's wamid) or, on Instagram, under
    another (measured 2026-12-27: the send returns one mid, the echo carries
    another), matched like ig_dedupe matches twins, by text and time. Either
    way the stored copy is claimed as the AI's, so it never reads as staff."""
    stored = text if settings.store_message_text else None
    echo = conn.execute(
        "select id from messages where conversation_id = %s and direction = 'out' and sent_via is distinct from 'api'"
        " and (external_id = %s or (text is not distinct from %s and sent_at between %s and %s))"
        " order by external_id = %s desc, id desc limit 1",
        (conversation_id, external_id, stored, now - timedelta(seconds=60), now + timedelta(seconds=60), external_id),
    ).fetchone()
    if echo:
        conn.execute("update messages set sent_via = 'api', msg_type = %s where id = %s", (msg_type, echo["id"]))
        store.recompute(conn, conversation_id, settings.hours)
        return
    conn.execute(
        "insert into messages (conversation_id, channel, external_id, direction, sent_at, msg_type, text, sent_via, origin)"
        " values (%s, %s, %s, 'out', %s, %s, %s, 'api', 'live')"
        " on conflict (channel, external_id) do update set sent_via = 'api', msg_type = excluded.msg_type,"
        " text = coalesce(messages.text, excluded.text)",
        (conversation_id, channel, external_id, now, msg_type, stored),
    )
    store.recompute(conn, conversation_id, settings.hours)


def answer(conn, settings: Settings, keys: Keys, switches: Switches, client, c: dict, now: datetime) -> str | None:
    """Look at one chat's turn. Returns the action taken, or None if it was
    not due or another run has it."""
    channel, conv_id = c["channel"], c["id"]
    mode = switches.mode(channel)
    msgs = chat_messages(conn, conv_id)
    turn_msgs = decide.turn(msgs)
    if not turn_msgs:
        return None
    turn_at = turn_msgs[-1].sent_at
    if not decide.is_due(turn_at, now, switches.wait_seconds):
        return None
    claim = conn.execute(
        "insert into ai_runs (conversation_id, channel, turn_at, mode) values (%s, %s, %s, %s)"
        " on conflict (conversation_id, turn_at) do nothing returning id",
        (conv_id, channel, turn_at, mode),
    ).fetchone()
    if claim is None:
        return None
    t = Turn(claim["id"], mode)
    try:
        held = staff_until(conn, conv_id, msgs, now, switches.staff_hold_hours)
        if held:
            t.f.update(action=decide.SKIP, send_status="none", reason=f"With staff until {held.isoformat()}")
            return decide.SKIP
        if month_spend(conn, now, settings.business_tz) >= switches.monthly_limit_usd:
            t.f.update(action=decide.BUDGET, send_status="none", reason="This month's AI limit is spent")
            return decide.BUDGET

        if decide.unreadable(turn_msgs):
            spoke = conn.execute("select language from ai_runs where conversation_id = %s and language is not null"
                                 " order by turn_at desc limit 1", (conv_id,)).fetchone()
            category, language = "media", spoke["language"] if spoke else "english"
        else:
            category, language = classify(client, keys, t, msgs, turn_msgs)
            language = decide.script_language(" ".join(m.text or "" for m in turn_msgs), language)
        previous = conn.execute(
            "select action from ai_runs where conversation_id = %s and id <> %s and action in ('reply', 'greet', 'close',"
            " 'quiet', 'handover') order by turn_at desc limit 1", (conv_id, t.run_id)).fetchone()
        first_at = turn_msgs[0].sent_at
        wrote_recently = any(m.direction == "out" and m.msg_type not in decide.QUIET_TYPES
                             and first_at - timedelta(hours=1) <= m.sent_at <= first_at for m in msgs)
        action = decide.HANDOVER if category == "media" else decide.action_for(
            category, shop_wrote_recently=wrote_recently, last_ai_action=previous["action"] if previous else None)
        reason = {"media": "Only a picture, voice note or file, which the AI cannot read",
                  decide.HANDOVER: f"Sorted as {category}", decide.SKIP: "Not about the shop"}.get(
            category if category == "media" else action, "")
        text = ""
        if action == decide.REPLY:
            action, text, reason = compose(client, keys, switches, t, channel, c["customer_phone"] or c["customer_id"],
                                           msgs, turn_msgs, now, settings.business_tz)
            action = decide.REPLY if action == "reply" else decide.HANDOVER
        if action in (decide.GREET, decide.CLOSE, decide.HANDOVER):
            text = decide.line(action, language)
        t.f.update(category=category, language=language, action=action, reply_text=text or None, reason=reason or None)

        if mode != LIVE:
            t.f["send_status"] = "trial" if action in decide.SENDS_TEXT or action == decide.QUIET else "none"
            return action
        if action == decide.SKIP:
            t.f["send_status"] = "none"
            return action

        # The customer may have written more, or staff answered, while the models thought.
        fresh = chat_messages(conn, conv_id)
        latest = decide.turn(fresh)
        if not latest or latest[-1].sent_at != turn_at:
            t.f.update(action=decide.SUPERSEDED, send_status="none", reason="The customer wrote again or staff answered first")
            return decide.SUPERSEDED

        if action == decide.QUIET:
            store.dismiss(conn, conv_id, settings.hours, now)
            t.f["send_status"] = "none"
            return action

        if channel == "whatsapp":
            ok, ext_id, err = send.whatsapp(client, keys.texnity_api_key, c["customer_phone"] or c["customer_id"], text)
        else:
            ok, ext_id, err = send.instagram(client, settings.ig_graph_base, settings.ig_api_version,
                                             settings.ig_account_id, instagram_api.token(conn, settings),
                                             c["customer_id"], text)
        if not ok:
            t.f.update(send_status="failed", send_error=err)
            return action
        sent_at = store.utcnow()
        record_sent(conn, settings, conv_id, channel, ext_id, text,
                    "ai_handover" if action == decide.HANDOVER else "text", sent_at)
        if action == decide.HANDOVER:
            conn.execute(
                "insert into ai_chat_state (conversation_id, handover_at) values (%s, %s)"
                " on conflict (conversation_id) do update set handover_at = excluded.handover_at, updated_at = now()",
                (conv_id, sent_at))
        t.f.update(send_status="sent", sent_external_id=ext_id,
                   send_usd=keys.whatsapp_reply_usd if channel == "whatsapp" else 0)
        return action
    except Exception as exc:  # noqa: BLE001 — recorded on the run; the wait still alerts staff
        t.f.update(action=decide.ERROR, send_status=t.f.get("send_status") or "none",
                   send_error=f"{type(exc).__name__}: {str(exc)[:200]}")
        log.error("AI run %s failed: %s", t.run_id, type(exc).__name__)
        return decide.ERROR
    finally:
        t.save(conn)


def run_due(conn: psycopg.Connection, settings: Settings, now: datetime | None = None,
            client: httpx.Client | None = None, keys: Keys | None = None) -> dict[str, int]:
    now = now or store.utcnow()
    keys = keys or Keys.from_env()
    switches = load(conn)
    channels = [ch for ch in ("whatsapp", "instagram") if switches.mode(ch) in (TRIAL, LIVE)]
    done: dict[str, int] = {}
    more = False
    if channels:
        rows = conn.execute(
            "select id, channel, customer_id, customer_phone from conversations"
            " where state = 'waiting' and waiting_origin = 'live' and channel = any(%s)"
            " and last_inbound_at between %s and %s order by last_inbound_at limit 40",
            (channels, now - decide.MAX_AGE, now - timedelta(seconds=switches.wait_seconds)),
        ).fetchall()
        own = client is None
        client = client or httpx.Client()
        started = time.monotonic()
        try:
            for c in rows:
                if sum(done.values()) >= PER_RUN or time.monotonic() - started > RUN_BUDGET_SECONDS:
                    more = True  # the rest on the clock's next call
                    break
                action = answer(conn, settings, keys, switches, client, c, now)
                if action:
                    done[action] = done.get(action, 0) + 1
        finally:
            if own:
                client.close()
    refresh_clock(conn, switches, store.utcnow(), more)
    if done:
        log.info("AI replies: %s", done)
    return done


# -- the reply clock ----------------------------------------------------------------------------------


def refresh_clock(conn: psycopg.Connection, switches: Switches, now: datetime, more: bool = False) -> datetime | None:
    """When the next turn falls due: the oldest waiting chat on a channel with
    the AI on whose customer is still inside the wait; now, when a run left
    due turns for later."""
    channels = [ch for ch in ("whatsapp", "instagram") if switches.mode(ch) != OFF]
    due = now if more else None
    if channels and not more:
        row = conn.execute(
            "select min(last_inbound_at) as at from conversations where state = 'waiting' and waiting_origin = 'live'"
            " and channel = any(%s) and last_inbound_at > %s",
            (channels, now - timedelta(seconds=switches.wait_seconds)),
        ).fetchone()
        if row and row["at"]:
            due = decide.due_at(row["at"], switches.wait_seconds)
    try:
        conn.execute("update reply_clock set due_at = %s, updated_at = now() where id", (due,))
    except psycopg.errors.UndefinedTable:
        pass
    return due


def nudge(conn: psycopg.Connection, affected: set[int]) -> None:
    """After new messages are stored: the turn they start falls due after the
    wait, never later than the clock already says. A failure here never stops
    the message being stored; the minute tick still runs the replies."""
    if not affected:
        return
    try:
        with conn.transaction():
            switches = load(conn)
            channels = [ch for ch in ("whatsapp", "instagram") if switches.mode(ch) != OFF]
            if not channels:
                return
            row = conn.execute(
                "select min(last_inbound_at) as at from conversations where id = any(%s) and state = 'waiting'"
                " and channel = any(%s)", (list(affected), channels)).fetchone()
            if row and row["at"]:
                due = decide.due_at(row["at"], switches.wait_seconds)
                conn.execute("update reply_clock set due_at = least(coalesce(due_at, %s), %s), updated_at = now()"
                             " where id", (due, due))
    except Exception as exc:  # noqa: BLE001
        log.error("could not update the reply clock: %s", type(exc).__name__)


def tick_safely(conn: psycopg.Connection, settings: Settings, http: httpx.Client | None = None) -> dict[str, int]:
    """The minute tick's fallback, for turns the database's reply clock did
    not call about. A failure here never stops the tick."""
    try:
        return run_due(conn, settings, client=http)
    except Exception as exc:  # noqa: BLE001
        log.error("AI replies not run: %s", type(exc).__name__)
        return {}
