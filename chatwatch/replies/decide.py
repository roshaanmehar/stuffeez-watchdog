"""The AI's rules, dependency-free so the suite drives the real thing.

A *turn* is the burst of messages a customer sent since the shop last wrote.
The AI looks at a turn once the customer has been quiet for the wait (30
seconds by default), sorts it with a cheap model into one of CATEGORIES, and:

* greeting   -> the fixed greeting, unless the shop wrote in the last hour
                (then a real reply, since "hi?" there is a nudge);
* question   -> a real reply from the reply model, which may still hand over;
* closing    -> one closing line; once one has gone, further "ok"/thanks are
                left quiet (the wait is closed without a message), so the
                conversation ends on the shop's message and cannot loop;
* collaboration, complaint, human -> "let me get a staff member" and the chat
                goes to staff; so does a turn of only pictures or voice notes,
                which the AI cannot read;
* spam       -> nothing; the wait stays open for staff as before.

A chat is *with staff* from a hand-over or a staff reply until a manager marks
it done or the staff hold (8 hours by default) runs out; the AI stays out.
"""

from __future__ import annotations

import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

CATEGORIES = ("greeting", "question", "closing", "collaboration", "complaint", "human", "spam")
LANGUAGES = ("english", "roman_urdu", "urdu")
HANDOVER_CATEGORIES = frozenset({"collaboration", "complaint", "human"})

# Actions an ai_runs row records.
REPLY, GREET, CLOSE, HANDOVER, QUIET, SKIP = "reply", "greet", "close", "handover", "quiet", "skip"
SUPERSEDED, BUDGET, ERROR = "superseded", "budget", "error"
SENDS_TEXT = frozenset({REPLY, GREET, CLOSE, HANDOVER})

# The fixed lines. Neutral "we", no mention of who or what is writing.
LINES = {
    GREET: {
        "english": "Hi! Welcome to Stuffeez 😊 How can we help you today?",
        "roman_urdu": "Assalam o Alaikum! Stuffeez mein khush aamdeed 😊 Hum aap ki kya madad kar sakte hain?",
        "urdu": "السلام علیکم! Stuffeez میں خوش آمدید 😊 ہم آپ کی کیا مدد کر سکتے ہیں؟",
    },
    HANDOVER: {
        "english": "Let me get a staff member for you, they will reply shortly.",
        "roman_urdu": "Hum aap ke liye staff member ko bula rahe hain, woh jald hi reply karenge.",
        "urdu": "ہم آپ کے لیے اسٹاف ممبر کو بلا رہے ہیں، وہ جلد ہی جواب دیں گے۔",
    },
    CLOSE: {
        "english": "Thank you for shopping with us! Let us know if we can help you with anything else 😊",
        "roman_urdu": "Stuffeez se shopping karne ka shukriya! Agar kisi aur cheez mein madad chahiye ho to zaroor batayein 😊",
        "urdu": "Stuffeez سے خریداری کا شکریہ! اگر کسی اور چیز میں مدد چاہیے ہو تو ضرور بتائیں 😊",
    },
}

ARABIC_SCRIPT = re.compile(r"[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]")
LATIN = re.compile(r"[A-Za-z]")


def line(action: str, language: str) -> str:
    return LINES[action].get(language) or LINES[action]["english"]


def script_language(text: str, fallback: str = "english") -> str:
    """Urdu when the turn is mostly in Urdu script; otherwise what the
    classifier said (English and Roman Urdu share an alphabet)."""
    arabic, latin = len(ARABIC_SCRIPT.findall(text or "")), len(LATIN.findall(text or ""))
    if arabic and arabic >= latin:
        return "urdu"
    if fallback == "urdu" and latin:
        return "roman_urdu"  # Urdu words in English letters (measured: the cheap model calls it urdu)
    return fallback if fallback in LANGUAGES else "english"


# -- the chat --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Msg:
    direction: str  # in | out
    sent_at: datetime
    msg_type: str
    text: str | None
    sent_via: str | None = None  # 'api' = the AI; 'app' or None = a person or the phone


# Types that are not a person writing: they neither make a turn nor end one.
QUIET_TYPES = frozenset({"reaction", "request_welcome", "system", "ephemeral", "deleted", "seen", "revoke", "edit",
                         "automated", "dismissed"})
PLACEHOLDER = {"image": "[sent a photo]", "sticker": "[sent a sticker]", "audio": "[sent a voice note]",
               "video": "[sent a video]", "document": "[sent a file]", "location": "[sent a location]",
               "contacts": "[sent a contact card]"}


def is_staff(m: Msg) -> bool:
    """A person at the shop wrote it (not the AI, not an order confirmation)."""
    return m.direction == "out" and m.sent_via != "api" and m.msg_type not in QUIET_TYPES and m.msg_type != "ai_handover"


def turn(messages: list[Msg]) -> list[Msg]:
    """The customer's messages since the shop last wrote, oldest first."""
    out: list[Msg] = []
    for m in sorted(messages, key=lambda m: m.sent_at):
        if m.msg_type in QUIET_TYPES:
            continue
        if m.direction == "out":
            out = []
        else:
            out.append(m)
    return out


def words(m: Msg) -> str:
    text = (m.text or "").strip()
    if m.msg_type in PLACEHOLDER:
        return f"{PLACEHOLDER[m.msg_type]} {text}".strip()
    return text


def unreadable(turn_msgs: list[Msg]) -> bool:
    """Only pictures, voice notes and files, with no words at all."""
    return bool(turn_msgs) and not any((m.text or "").strip() and not re.fullmatch(r"\[.*\]", (m.text or "").strip())
                                       for m in turn_msgs)


def transcript(messages: list[Msg], limit: int = 24) -> str:
    """The chat as the models read it: who said what, newest last."""
    lines = []
    for m in sorted(messages, key=lambda m: m.sent_at)[-limit:]:
        if m.msg_type in QUIET_TYPES and m.msg_type != "automated":
            continue
        who = "Customer" if m.direction == "in" else ("Shop (automatic message)" if m.msg_type == "automated" else "Shop")
        said = words(m) or "[a message with no text]"
        lines.append(f"{who}: {said}")
    return "\n".join(lines)


# -- when, and whether --------------------------------------------------------------------------


def with_staff(handover_at: datetime | None, done_at: datetime | None, staff_at: datetime | None, now: datetime,
               hold_hours: float) -> datetime | None:
    """Until when the chat is with staff, or None when the AI may answer."""
    latest = max((t for t in (handover_at, staff_at) if t is not None), default=None)
    if latest is None or (done_at is not None and done_at >= latest):
        return None
    until = latest + timedelta(hours=hold_hours)
    return until if until > now else None


def due_at(turn_at: datetime, wait_seconds: int) -> datetime:
    return turn_at + timedelta(seconds=wait_seconds)


MAX_AGE = timedelta(minutes=10)  # an older turn (after an outage, a replay) is left for staff


def is_due(turn_at: datetime, now: datetime, wait_seconds: int) -> bool:
    return due_at(turn_at, wait_seconds) <= now <= turn_at + MAX_AGE


def action_for(category: str, *, shop_wrote_recently: bool, last_ai_action: str | None) -> str:
    if category in HANDOVER_CATEGORIES:
        return HANDOVER
    if category == "spam":
        return SKIP
    if category == "closing":
        return QUIET if last_ai_action in (CLOSE, QUIET) else CLOSE
    if category == "greeting" and not shop_wrote_recently:
        return GREET
    return REPLY


# -- money ------------------------------------------------------------------------------------------


def month_start(now: datetime, tz: str) -> datetime:
    local = now.astimezone(ZoneInfo(tz))
    return local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def projected(spent: float, now: datetime, tz: str) -> float:
    """This month's spend so far, run on to the month's end at the same pace."""
    local = now.astimezone(ZoneInfo(tz))
    days = monthrange(local.year, local.month)[1]
    elapsed = (local - month_start(now, tz)).total_seconds() / 86400
    return spent if elapsed <= 0 else spent * days / max(elapsed, 1)


PRICES = {  # USD per million tokens: input, cached input, output (OpenAI, measured 2026-12-27)
    "gpt-5.4-nano": (0.20, 0.02, 1.25),
    "gpt-5.4-mini": (0.75, 0.075, 4.50),
}  # any other model is costed at gpt-5.4-mini's prices until it is added here


def ai_cost(model: str, tokens_in: int, tokens_cached: int, tokens_out: int) -> float:
    base = next((p for name, p in PRICES.items() if model == name or model.startswith(name + "-")), PRICES["gpt-5.4-mini"])
    fresh = max(0, tokens_in - tokens_cached)
    return (fresh * base[0] + tokens_cached * base[1] + tokens_out * base[2]) / 1_000_000
