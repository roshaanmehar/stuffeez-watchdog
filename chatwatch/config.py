"""Every setting comes from the environment. No secret lives in code.

``.env.example`` lists every variable by name; this module is the one reader.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import timedelta
from functools import cached_property

from .business_hours import BusinessHours
from .sla import Thresholds

WA_PROVIDERS = ("360dialog", "meta", "ycloud", "none")


def _get(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _int(name: str, default: int) -> int:
    raw = _get(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a whole number, got {raw!r}") from exc


def _float(name: str, default: float) -> float:
    raw = _get(name)
    return float(raw) if raw else default


def _bool(name: str, default: bool) -> bool:
    raw = _get(name).lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"{name} must be true or false, got {raw!r}")


def _list(name: str) -> tuple[str, ...]:
    return tuple(p.strip() for p in _get(name).split(",") if p.strip())


@dataclass(frozen=True)
class Settings:
    database_url: str

    # WhatsApp provider and its webhook authentication
    wa_provider: str
    wa_signing_secret: str  # 360dialog platform secret / Meta app secret / YCloud endpoint secret
    wa_webhook_token: str  # shared secret sent back in a custom header (360dialog `headers`)
    wa_verify_token: str  # Meta GET handshake (direct Cloud API only)
    wa_business_numbers: tuple[str, ...]  # the shop's own number(s), digits only

    # Instagram (API with Instagram Login)
    ig_app_secrets: tuple[str, ...]  # Instagram app secret, and the Meta app secret: either may sign
    ig_account_id: str  # the shop's IG professional account id (webhook entry.id)
    ig_poll_seconds: int  # 0 = off; else poll the Conversations API as a safety net
    ig_verify_token: str
    ig_access_token: str  # optional: looks up a customer's @username for alerts
    ig_api_version: str

    # Shop hours and thresholds
    business_tz: str
    business_hours_spec: str
    closed_dates: str
    sla_staff_seconds: int
    sla_manager_seconds: int
    stale_after_hours: int
    silence_alert_hours: float
    sla_tick_seconds: int

    # Alerts
    alerts_enabled: bool
    telegram_bot_token: str
    telegram_staff_chat_ids: tuple[str, ...]
    telegram_manager_chat_ids: tuple[str, ...]
    alert_show_full_number: bool
    public_base_url: str

    # Dashboard
    dashboard_user: str
    dashboard_password: str

    # Personal data
    store_message_text: bool
    message_text_retention_days: int
    raw_event_retention_days: int
    message_retention_days: int

    log_level: str

    @classmethod
    def from_env(cls) -> "Settings":
        provider = _get("WA_PROVIDER", "360dialog").lower()
        if provider not in WA_PROVIDERS:
            raise ValueError(f"WA_PROVIDER must be one of {WA_PROVIDERS}, got {provider!r}")
        s = cls(
            database_url=_get("DATABASE_URL", "postgresql://chatwatch:chatwatch@127.0.0.1:5434/chatwatch"),
            wa_provider=provider,
            wa_signing_secret=_get("WA_SIGNING_SECRET"),
            wa_webhook_token=_get("WA_WEBHOOK_TOKEN"),
            wa_verify_token=_get("WA_VERIFY_TOKEN"),
            wa_business_numbers=tuple("".join(c for c in n if c.isdigit()) for n in _list("WA_BUSINESS_NUMBERS")),
            ig_app_secrets=_list("IG_APP_SECRETS"),
            ig_account_id=_get("IG_ACCOUNT_ID"),
            ig_poll_seconds=_int("IG_POLL_SECONDS", 0),
            ig_verify_token=_get("IG_VERIFY_TOKEN"),
            ig_access_token=_get("IG_ACCESS_TOKEN"),
            ig_api_version=_get("IG_API_VERSION", "v27.0"),
            business_tz=_get("BUSINESS_TZ", "Asia/Karachi"),
            business_hours_spec=_get("BUSINESS_HOURS", "mon-sun 10:00-22:00"),
            closed_dates=_get("CLOSED_DATES"),
            sla_staff_seconds=_int("SLA_STAFF_SECONDS", 120),
            sla_manager_seconds=_int("SLA_MANAGER_SECONDS", 600),
            stale_after_hours=_int("STALE_AFTER_HOURS", 72),
            silence_alert_hours=_float("SILENCE_ALERT_HOURS", 4),
            sla_tick_seconds=_int("SLA_TICK_SECONDS", 30),
            alerts_enabled=_bool("ALERTS_ENABLED", False),
            telegram_bot_token=_get("TELEGRAM_BOT_TOKEN"),
            telegram_staff_chat_ids=_list("TELEGRAM_STAFF_CHAT_IDS"),
            telegram_manager_chat_ids=_list("TELEGRAM_MANAGER_CHAT_IDS"),
            alert_show_full_number=_bool("ALERT_SHOW_FULL_NUMBER", False),
            public_base_url=_get("PUBLIC_BASE_URL").rstrip("/"),
            dashboard_user=_get("DASHBOARD_USER", "admin"),
            dashboard_password=_get("DASHBOARD_PASSWORD"),
            store_message_text=_bool("STORE_MESSAGE_TEXT", True),
            message_text_retention_days=_int("MESSAGE_TEXT_RETENTION_DAYS", 180),
            raw_event_retention_days=_int("RAW_EVENT_RETENTION_DAYS", 30),
            message_retention_days=_int("MESSAGE_RETENTION_DAYS", 730),
            log_level=_get("LOG_LEVEL", "INFO").upper(),
        )
        if s.sla_manager_seconds < s.sla_staff_seconds:
            raise ValueError("SLA_MANAGER_SECONDS must not be shorter than SLA_STAFF_SECONDS")
        s.hours  # parse now so a bad BUSINESS_HOURS fails at start-up, not at the first tick
        return s

    @cached_property
    def hours(self) -> BusinessHours:
        return BusinessHours.parse(self.business_hours_spec, self.business_tz, self.closed_dates)

    @property
    def thresholds(self) -> Thresholds:
        return Thresholds(
            staff_seconds=self.sla_staff_seconds,
            manager_seconds=self.sla_manager_seconds,
            stale_after=timedelta(hours=self.stale_after_hours),
        )
