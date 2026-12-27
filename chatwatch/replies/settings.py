"""What the AI runs with.

Keys and models come from the environment (Vercel; never the database).
The switches come from shop_settings rows whose keys start with ``ai_``,
which managers change in the app; shop_settings.effective() ignores them, so
the alert settings and these never mix.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

OFF, TRIAL, LIVE = "off", "trial", "live"
MODES = (OFF, TRIAL, LIVE)


@dataclass(frozen=True)
class Keys:
    openai_api_key: str
    texnity_api_key: str
    shopify_shop_domain: str
    shopify_client_id: str
    shopify_client_secret: str
    shopify_api_version: str
    classify_model: str
    reply_model: str
    whatsapp_reply_usd: float  # Meta's price per service message (LANES.md, costs)

    @classmethod
    def from_env(cls) -> "Keys":
        g = lambda name, default="": os.environ.get(name, default).strip()  # noqa: E731
        return cls(
            openai_api_key=g("OPENAI_API_KEY"),
            texnity_api_key=g("TEXNITY_API_KEY"),
            shopify_shop_domain=g("SHOPIFY_SHOP_DOMAIN"),
            shopify_client_id=g("SHOPIFY_CLIENT_ID"),
            shopify_client_secret=g("SHOPIFY_CLIENT_SECRET"),
            shopify_api_version=g("SHOPIFY_API_VERSION", "2026-10"),
            classify_model=g("AI_CLASSIFY_MODEL", "gpt-5.4-nano"),
            reply_model=g("AI_REPLY_MODEL", "gpt-5.4-mini"),
            whatsapp_reply_usd=float(g("WHATSAPP_REPLY_USD", "0.015") or 0.015),
        )

    @property
    def shopify_ready(self) -> bool:
        return bool(self.shopify_shop_domain and self.shopify_client_id and self.shopify_client_secret)

    def missing(self) -> list[str]:
        out = [n for n, v in (("OPENAI_API_KEY", self.openai_api_key), ("TEXNITY_API_KEY", self.texnity_api_key)) if not v]
        if not self.shopify_ready:
            out.append("SHOPIFY_SHOP_DOMAIN, SHOPIFY_CLIENT_ID, SHOPIFY_CLIENT_SECRET")
        return out


@dataclass(frozen=True)
class Switches:
    mode_whatsapp: str = OFF
    mode_instagram: str = OFF
    wait_seconds: int = 30  # how long the customer must be quiet before the AI answers
    staff_hold_hours: float = 8  # the AI stays out of a chat this long after a hand-over or a staff reply
    monthly_limit_usd: float = 40  # OpenAI and WhatsApp together; at the limit the AI stops sending
    shop_rules: str = ""

    def mode(self, channel: str) -> str:
        return self.mode_whatsapp if channel == "whatsapp" else self.mode_instagram


# name -> (type, low, high); stored under "ai_<name>" in shop_settings.
EDITABLE: dict[str, tuple[type, float | None, float | None]] = {
    "mode_whatsapp": (str, None, None),
    "mode_instagram": (str, None, None),
    "wait_seconds": (int, 10, 300),
    "staff_hold_hours": (float, 0.5, 72),
    "monthly_limit_usd": (float, 0, 1000),
    "shop_rules": (str, None, None),
}
PREFIX = "ai_"
MAX_RULES = 12000


class SwitchError(ValueError):
    """A value a manager typed that cannot be used. The message says why."""


def load(conn: psycopg.Connection) -> Switches:
    try:
        rows = conn.execute("select key, value from shop_settings where key like 'ai\\_%'").fetchall()
    except psycopg.errors.UndefinedTable:
        return Switches()
    found = {r["key"][len(PREFIX):]: r["value"] for r in rows if r["key"][len(PREFIX):] in EDITABLE}
    return replace(Switches(), **found) if found else Switches()


def save(conn: psycopg.Connection, changes: dict[str, Any], by: str) -> Switches:
    """Check everything first, then write; a bad value changes nothing."""
    clean: dict[str, Any] = {}
    for name, value in changes.items():
        if name not in EDITABLE:
            raise SwitchError(f"{name} cannot be changed here.")
        kind, low, high = EDITABLE[name]
        if name.startswith("mode_"):
            if value not in MODES:
                raise SwitchError("The AI is off, on trial or live.")
            clean[name] = value
            continue
        try:
            v = kind(value)
        except (TypeError, ValueError):
            raise SwitchError(f"{name} needs a {kind.__name__}.")
        if kind is str and len(v) > MAX_RULES:
            raise SwitchError(f"The shop rules can be at most {MAX_RULES} characters.")
        if low is not None and (v < low or (high is not None and v > high)):
            raise SwitchError(f"{name} must be between {low:g} and {high:g}.")
        clean[name] = v
    with conn.transaction():
        for name, v in clean.items():
            conn.execute(
                "insert into shop_settings (key, value, updated_by) values (%s, %s, %s)"
                " on conflict (key) do update set value = excluded.value, updated_by = excluded.updated_by,"
                " updated_at = now()",
                (PREFIX + name, Jsonb(v), by),
            )
    return load(conn)
