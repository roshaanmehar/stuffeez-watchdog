"""Post recorded or generated webhooks to a running watchdog, signed the way the
real provider signs them.

    python scripts/replay.py tests/fixtures/wa_meta_inbound.json --now
    python scripts/replay.py tests/fixtures/ig_events.json --now
    python scripts/replay.py scenario waiting                  # a customer asks; nobody answers
    python scripts/replay.py scenario answered --after 90      # ...and staff answer 90 s later
    python scripts/replay.py scenario waiting --channel instagram

Reads WA_PROVIDER, WA_SIGNING_SECRET, WA_WEBHOOK_TOKEN, WA_BUSINESS_NUMBERS and
IG_APP_SECRETS from the environment or from .env in the current directory, so
the signatures match what the server expects. ``--now`` shifts every
timestamp in a fixture so its newest message is "now", which is what makes
the SLA clock and the alerts fire during a local test.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from chatwatch import security  # noqa: E402


def load_env(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


# -- time shifting -----------------------------------------------------------

TIME_KEYS = ("timestamp", "sendTime", "createTime", "time")


def _walk(node, fn):
    if isinstance(node, dict):
        for k, v in list(node.items()):
            if k in TIME_KEYS and not isinstance(v, (dict, list)):
                node[k] = fn(k, v)
            else:
                _walk(v, fn)
    elif isinstance(node, list):
        for item in node:
            _walk(item, fn)


def _as_dt(v):
    if isinstance(v, str) and "T" in v:
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    n = float(v)
    return datetime.fromtimestamp(n / 1000 if n > 1e12 else n, tz=timezone.utc)


def _like(original, dt: datetime):
    if isinstance(original, str) and "T" in original:
        return dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    if isinstance(original, (int, float)) and original > 1e12:
        return int(dt.timestamp() * 1000)
    if isinstance(original, str):
        return str(int(dt.timestamp()))
    return int(dt.timestamp())


def shift_to_now(payload):
    seen = []
    _walk(payload, lambda k, v: (seen.append(_as_dt(v)), v)[1])
    if not seen:
        return payload
    delta = datetime.now(timezone.utc) - max(seen)
    _walk(payload, lambda k, v: _like(v, _as_dt(v) + delta))
    return payload


# -- signing and posting -------------------------------------------------------


def headers_for(channel: str, body: bytes) -> dict[str, str]:
    h = {"Content-Type": "application/json"}
    if channel == "instagram":
        secrets = [s for s in os.environ.get("IG_APP_SECRETS", "").split(",") if s.strip()]
        if secrets:
            h["X-Hub-Signature-256"] = security.sign_meta(body, secrets[0].strip())
        return h
    provider = os.environ.get("WA_PROVIDER", "360dialog")
    secret = os.environ.get("WA_SIGNING_SECRET", "")
    if provider == "ycloud" and secret:
        h["YCloud-Signature"] = security.sign_ycloud(body, secret, int(time.time()))
    elif provider == "meta" and secret:
        h["X-Hub-Signature-256"] = security.sign_meta(body, secret)
    elif provider == "360dialog":
        if secret:
            h["x-360dialog-signature"] = security.sign_360dialog(body, secret)
        if os.environ.get("WA_WEBHOOK_TOKEN"):
            h["X-Chatwatch-Token"] = os.environ["WA_WEBHOOK_TOKEN"]
    return h


def post(url: str, channel: str, payload) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    r = httpx.post(f"{url}/webhooks/{channel}", content=body, headers=headers_for(channel, body), timeout=15)
    print(f"{channel}: HTTP {r.status_code} {r.text[:80]}")
    r.raise_for_status()


# -- generated scenarios -------------------------------------------------------


def business_number() -> str:
    return (os.environ.get("WA_BUSINESS_NUMBERS", "923000000000").split(",")[0]).strip()


def wa_payload(direction: str, customer: str, at: datetime, text: str):
    provider = os.environ.get("WA_PROVIDER", "360dialog")
    wamid = "wamid.REPLAY-" + uuid.uuid4().hex[:12]
    biz = business_number()
    if provider == "ycloud":
        msg = {"wamid": wamid, "type": "text", "text": {"body": text}, "sendTime": _like("T", at)}
        if direction == "in":
            msg.update({"from": "+" + customer, "to": "+" + biz, "customerProfile": {"name": "Test Customer"}})
            return {"id": "evt_" + wamid, "type": "whatsapp.inbound_message.received", "whatsappInboundMessage": msg}
        msg.update({"from": "+" + biz, "to": "+" + customer})
        return {"id": "evt_" + wamid, "type": "whatsapp.smb.message.echoes", "whatsappMessage": msg}
    m = {"id": wamid, "timestamp": str(int(at.timestamp())), "type": "text", "text": {"body": text}}
    value = {"messaging_product": "whatsapp", "metadata": {"display_phone_number": biz, "phone_number_id": "0"}}
    if direction == "in":
        value.update({"contacts": [{"profile": {"name": "Test Customer"}, "wa_id": customer}], "messages": [{**m, "from": customer}]})
        field = "messages"
    else:
        value.update({"message_echoes": [{**m, "from": biz, "to": customer}]})
        field = "smb_message_echoes"
    return {"object": "whatsapp_business_account", "entry": [{"id": "0", "changes": [{"field": field, "value": value}]}]}


def ig_payload(direction: str, customer: str, at: datetime, text: str):
    account = os.environ.get("IG_ACCOUNT_ID") or "17841400000000001"
    sender, recipient = (customer, account) if direction == "in" else (account, customer)
    message = {"mid": "aWdf-REPLAY-" + uuid.uuid4().hex[:12], "text": text}
    if direction == "out":
        message["is_echo"] = True
    return {
        "object": "instagram",
        "entry": [{"id": account, "time": int(at.timestamp() * 1000), "messaging": [
            {"sender": {"id": sender}, "recipient": {"id": recipient}, "timestamp": int(at.timestamp() * 1000), "message": message}
        ]}],
    }


def main() -> None:
    load_env()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("files", nargs="+", help="fixture files, or: scenario waiting|answered")
    p.add_argument("--url", default=os.environ.get("REPLAY_URL", "http://localhost:8000"))
    p.add_argument("--channel", choices=("whatsapp", "instagram"))
    p.add_argument("--now", action="store_true", help="shift fixture timestamps so the newest is now")
    p.add_argument("--customer", default=None, help="customer number (WhatsApp) or IGSID (Instagram)")
    p.add_argument("--after", type=int, default=90, help="scenario answered: seconds until the reply")
    a = p.parse_args()

    if a.files[0] == "scenario":
        kind = a.files[1] if len(a.files) > 1 else "waiting"
        channel = a.channel or "whatsapp"
        customer = a.customer or ("923001234567" if channel == "whatsapp" else "IGSID-REPLAY-1")
        build = wa_payload if channel == "whatsapp" else ig_payload
        now = datetime.now(timezone.utc)
        if kind == "answered":
            post(a.url, channel, build("in", customer, now - timedelta(seconds=a.after), "Is this in stock? (replay)"))
            post(a.url, channel, build("out", customer, now, "Yes, it is. (replay)"))
        else:
            post(a.url, channel, build("in", customer, now, "Hello, anyone there? (replay)"))
        return

    for f in a.files:
        path = Path(f)
        channel = a.channel or ("instagram" if path.name.startswith("ig_") else "whatsapp")
        payload = json.loads(path.read_text(encoding="utf-8"))
        if a.now:
            payload = shift_to_now(payload)
        for item in payload if isinstance(payload, list) else [payload]:
            post(a.url, channel, item)


if __name__ == "__main__":
    main()
