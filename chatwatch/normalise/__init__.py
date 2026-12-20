"""Provider payloads in, the internal model (chatwatch.models) out.

Each normaliser is a pure function of the parsed JSON body, so the suite feeds
it recorded payloads and asserts on what comes out.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def digits(value: Any) -> str:
    return "".join(c for c in str(value or "") if c.isdigit())


def from_epoch(value: Any, millis: bool = False) -> datetime | None:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    if millis:
        n /= 1000.0
    return datetime.fromtimestamp(n, tz=timezone.utc)


def from_iso(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def clip(text: Any, limit: int = 4000) -> str | None:
    if text is None:
        return None
    s = str(text)
    return s if len(s) <= limit else s[:limit]
