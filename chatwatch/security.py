"""Webhook authentication. Every check here runs on the raw request bytes.

The signature is checked against the body exactly as it arrived. Parsing the
JSON and re-serialising it changes whitespace and key order, and the HMAC no
longer matches — so the web layer must hand these functions ``await request.body()``.
"""

from __future__ import annotations

import hashlib
import hmac


def _hex_hmac(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def sign_meta(body: bytes, secret: str) -> str:
    """The X-Hub-Signature-256 value Meta would send (used by tests and the replay script)."""
    return "sha256=" + _hex_hmac(secret, body)


def verify_meta(body: bytes, header: str | None, secret: str) -> bool:
    """Meta (WhatsApp Cloud API and Instagram): ``X-Hub-Signature-256: sha256=<hex>``."""
    if not secret or not header or not header.startswith("sha256="):
        return False
    return hmac.compare_digest(_hex_hmac(secret, body), header[len("sha256=") :].strip().lower())


def sign_360dialog(body: bytes, secret: str) -> str:
    return _hex_hmac(secret, body)


def verify_360dialog(body: bytes, header: str | None, secret: str) -> bool:
    """360dialog: ``x-360dialog-signature: <hex>`` — HMAC-SHA256 of the raw body, no timestamp."""
    if not secret or not header:
        return False
    return hmac.compare_digest(_hex_hmac(secret, body), header.strip().lower())


def verify_meta_any(body: bytes, header: str | None, secrets: tuple[str, ...]) -> bool:
    """Instagram Login apps sign with the *Instagram* app secret, not the one on
    App settings > Basic (measured by others in 2026; Meta's page does not say).
    Configure both and accept either."""
    return any(verify_meta(body, header, s) for s in secrets if s)


def sign_ycloud(body: bytes, secret: str, timestamp: int) -> str:
    return f"t={timestamp},s=" + _hex_hmac(secret, f"{timestamp}.".encode() + body)


def verify_ycloud(body: bytes, header: str | None, secret: str) -> bool:
    """YCloud: ``YCloud-Signature: t=<unix seconds>,s=<hex>``, HMAC-SHA256 of
    ``"{t}." + raw body`` with the endpoint secret (``whsec_...``).

    The timestamp is not held to a freshness window: YCloud retries for hours,
    and a replayed message is harmless because messages are keyed by wamid.
    """
    if not secret or not header:
        return False
    parts = dict(p.split("=", 1) for p in header.split(",") if "=" in p)
    t, s = parts.get("t", "").strip(), parts.get("s", "").strip().lower()
    if not t.isdigit() or not s:
        return False
    return hmac.compare_digest(_hex_hmac(secret, f"{t}.".encode() + body), s)


def verify_shared_token(presented: str | None, expected: str) -> bool:
    """A secret the provider sends back in a custom header we configured on the webhook."""
    if not expected or not presented:
        return False
    return hmac.compare_digest(presented.encode("utf-8"), expected.encode("utf-8"))
