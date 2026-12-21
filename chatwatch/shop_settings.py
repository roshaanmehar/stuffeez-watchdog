"""Settings a manager changes in the app (migration 004's shop_settings).

The environment gives the defaults; a row in shop_settings overrides one.
``effective()`` is what every request and every tick uses, so a change in the
app takes effect on the next minute with nothing to redeploy.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from .business_hours import BusinessHours, HoursError
from .config import Settings

# name -> (type, minimum, maximum); seconds are whole numbers.
EDITABLE: dict[str, tuple[type, float | None, float | None]] = {
    "sla_staff_seconds": (int, 30, 3600),
    "sla_manager_seconds": (int, 60, 86400),
    "repeat_every_seconds": (int, 0, 3600),
    "loud_after_seconds": (int, 0, 86400),
    "stale_after_hours": (int, 1, 720),
    "silence_alert_hours": (float, 0, 48),
    "business_hours_spec": (str, None, None),
    "closed_dates": (str, None, None),
    "notify_with_text": (bool, None, None),
}


class SettingsError(ValueError):
    """A value a manager typed that cannot be used. The message says why."""


def overrides(conn: psycopg.Connection) -> dict[str, Any]:
    return {r["key"]: r["value"] for r in conn.execute("select key, value from shop_settings") if r["key"] in EDITABLE}


def effective(conn: psycopg.Connection, base: Settings) -> Settings:
    try:
        rows = overrides(conn)
    except psycopg.errors.UndefinedTable:
        return base  # before migration 004 is applied
    return replace(base, **rows) if rows else base


def current(s: Settings) -> dict[str, Any]:
    return {name: getattr(s, name) for name in EDITABLE}


def save(conn: psycopg.Connection, base: Settings, changes: dict[str, Any], by: str) -> Settings:
    """Validate everything first, then write; a bad value changes nothing."""
    clean: dict[str, Any] = {}
    for name, value in changes.items():
        if name not in EDITABLE:
            raise SettingsError(f"{name} cannot be changed here.")
        kind, low, high = EDITABLE[name]
        try:
            v = kind(value) if kind is not bool else bool(value)
        except (TypeError, ValueError):
            raise SettingsError(f"{name} needs a {kind.__name__}.")
        if low is not None and v < low or high is not None and v > high:
            raise SettingsError(f"{name} must be between {low:g} and {high:g}.")
        clean[name] = v
    candidate = replace(effective(conn, base), **clean)
    try:
        BusinessHours.parse(candidate.business_hours_spec, candidate.business_tz, candidate.closed_dates)
    except HoursError as exc:
        raise SettingsError(f"Opening hours could not be read: {exc}.")
    if candidate.sla_manager_seconds < candidate.sla_staff_seconds:
        raise SettingsError("The manager alert cannot come before the staff alert.")
    with conn.transaction():
        for name, v in clean.items():
            conn.execute(
                "insert into shop_settings (key, value, updated_by) values (%s, %s, %s)"
                " on conflict (key) do update set value = excluded.value, updated_by = excluded.updated_by, updated_at = now()",
                (name, Jsonb(v), by),
            )
    return candidate
