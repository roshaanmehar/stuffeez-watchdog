"""Sending one reply: WhatsApp through Texnity, Instagram through Meta.

Both return (ok, the message's id, an error to record). The id is what the
provider's webhook will carry back for the same message (Texnity's wamid,
Instagram's mid), so the copy that comes back is recognised as the AI's and
not mistaken for a person at the shop. Errors say the status and the
provider's words, never the message.
"""

from __future__ import annotations

import re

import httpx

TEXNITY = "https://api.texnity.com/v2/send/service-message"


def whatsapp(client: httpx.Client, api_key: str, phone: str, text: str) -> tuple[bool, str | None, str | None]:
    """Texnity measured 2026-12-27 (docs/TEXNITY.md): the key in the body,
    201 with success, message_id and wamid; a closed 24-hour window is 403;
    a wrong key is 200 with success false. So success is read, not the status."""
    if not api_key:
        return False, None, "TEXNITY_API_KEY is not set"
    to = re.sub(r"\D", "", phone or "")
    try:
        r = client.post(TEXNITY, json={"phone_number": to, "message": text, "api_key": api_key},
                        headers={"Accept": "application/json"}, timeout=30)
    except httpx.HTTPError as exc:
        return False, None, f"no answer from Texnity ({type(exc).__name__})"
    try:
        d = r.json()
    except ValueError:
        return False, None, f"Texnity HTTP {r.status_code}"
    if d.get("success") is True:
        return True, str(d.get("wamid") or f"texnity:{d.get('message_id')}"), None
    msg = str(d.get("message") or "refused")[:200].replace(api_key, "<key>")
    return False, None, f"Texnity HTTP {r.status_code}: {msg}"


def instagram(client: httpx.Client, graph_base: str, version: str, account_id: str, token: str, recipient: str,
              text: str) -> tuple[bool, str | None, str | None]:
    """Measured 2026-12-27: POST /{IG account}/messages with the system-user
    token answers 200 with recipient_id and message_id, to an account with no
    role on the app."""
    if not token or not account_id:
        return False, None, "the Instagram token or account is not set"
    try:
        r = client.post(f"{graph_base}/{version}/{account_id}/messages",
                        json={"recipient": {"id": recipient}, "message": {"text": text}},
                        headers={"Authorization": f"Bearer {token}"}, timeout=30)
    except httpx.HTTPError as exc:
        return False, None, f"no answer from Instagram ({type(exc).__name__})"
    try:
        d = r.json()
    except ValueError:
        d = {}
    if r.status_code == 200 and d.get("message_id"):
        return True, str(d["message_id"]), None
    err = d.get("error") or {}
    return False, None, f"Instagram HTTP {r.status_code}: {str(err.get('message') or 'refused')[:200]}"
