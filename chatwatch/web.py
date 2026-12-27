"""The whole HTTP surface, served by one Vercel Python function (api/index.py).

* ``/webhooks/whatsapp`` and ``/webhooks/instagram``: check the signature on
  the raw bytes, store the body as a raw event (committed first, so nothing is
  lost), then process that event straight away and answer 200. If processing
  fails the event stays pending and the next cron tick retries it. If the
  database cannot take the row the answer is 503 so the provider retries.
* ``/api/cron/tick``: Vercel Cron, once a minute, with ``Bearer CRON_SECRET``.
* ``/api/*``: the staff app's calls, each with a Clerk session token.
* ``/``, ``/sw.js``, ``/manifest.webmanifest``, ``/static/*``: the staff app.
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Any

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from . import metrics, security, shop_settings, store, team
from .alerts import AlertBatch
from .clerk_auth import AuthError, ClerkVerifier, bearer, frontend_api
from .config import Settings, load_dotenv
from .db import connect
from .push import WebPushSender
from .worker import tick

log = logging.getLogger("chatwatch.web")

STATIC = Path(__file__).parent / "static"
NO_CACHE = {"Cache-Control": "no-cache"}

load_dotenv()  # local runs; a no-op on Vercel, where there is no .env file
SETTINGS = Settings.from_env()
logging.basicConfig(level=SETTINGS.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")

_verifier: ClerkVerifier | None = None


def settings() -> Settings:
    return SETTINGS


def verifier() -> ClerkVerifier:
    global _verifier
    if _verifier is None:
        if not SETTINGS.clerk_publishable_key:
            raise HTTPException(503, "CLERK_PUBLISHABLE_KEY is not set")
        _verifier = ClerkVerifier(SETTINGS.clerk_publishable_key, SETTINGS.clerk_authorized_parties)
    return _verifier


def db():
    return connect(SETTINGS.database_url)


# -- webhooks -----------------------------------------------------------------


def whatsapp_authorised(headers, body: bytes, s: Settings) -> bool:
    if s.wa_provider == "ycloud":
        return security.verify_ycloud(body, headers.get("ycloud-signature"), s.wa_signing_secret)
    if s.wa_provider == "meta":
        return security.verify_meta(body, headers.get("x-hub-signature-256"), s.wa_signing_secret)
    if s.wa_provider == "360dialog":
        if not s.wa_signing_secret and not s.wa_webhook_token:
            return False  # refuse to run open: one of the two must be configured
        if s.wa_signing_secret and not security.verify_360dialog(body, headers.get("x-360dialog-signature"), s.wa_signing_secret):
            return False
        if s.wa_webhook_token and not security.verify_shared_token(headers.get("x-chatwatch-token"), s.wa_webhook_token):
            return False
        return True
    return False


def _hub_challenge(request: Request, verify_token: str) -> PlainTextResponse:
    q = request.query_params
    if verify_token and q.get("hub.mode") == "subscribe" and security.verify_shared_token(q.get("hub.verify_token"), verify_token):
        return PlainTextResponse(q.get("hub.challenge", ""))
    raise HTTPException(403, "verification failed")


async def _accept(body: bytes, channel: str, provider: str, authorised: bool) -> PlainTextResponse:
    if not authorised:
        # Never log the body: it is somebody's message.
        log.warning("%s webhook rejected: bad or missing signature (%d bytes)", channel, len(body))
        raise HTTPException(401, "invalid signature")
    try:
        payload = json.loads(body)
    except ValueError:
        raise HTTPException(400, "body is not JSON")

    def store_then_process() -> int:
        with db() as conn:
            event_id = store.insert_raw_event(conn, channel, provider, payload)
            try:
                store.process_next(conn, shop_settings.effective(conn, SETTINGS), event_id=event_id)
            except Exception as exc:  # noqa: BLE001 — stored; the cron tick retries it
                log.error("raw event %s stored but not processed yet: %s", event_id, type(exc).__name__)
            return event_id

    try:
        event_id = await run_in_threadpool(store_then_process)
    except Exception as exc:  # noqa: BLE001
        log.error("could not store %s webhook, asking the sender to retry: %s", channel, type(exc).__name__)
        raise HTTPException(503, "temporarily unavailable")
    log.info("%s webhook stored as raw event %s (%d bytes)", channel, event_id, len(body))
    return PlainTextResponse("ok")


@app.get("/webhooks/whatsapp")
async def whatsapp_verify(request: Request):
    return _hub_challenge(request, SETTINGS.wa_verify_token)


SIGNATURE_HEADERS = ("ycloud-signature", "x-webhook-endpoint-id", "x-360dialog-signature", "x-hub-signature-256")


@app.post("/webhooks/whatsapp")
async def whatsapp_webhook(request: Request):
    body = await request.body()
    ok = whatsapp_authorised(request.headers, body, SETTINGS)
    if not ok and SETTINGS.wa_signature_mode == "quarantine":
        # Keep it, unprocessed, with the exact bytes: if the check itself is
        # wrong, nothing sent once (the history import) is lost.
        headers = {h: request.headers[h] for h in SIGNATURE_HEADERS if h in request.headers}
        headers["header_names"] = ",".join(sorted(request.headers.keys()))

        def keep() -> int:
            with db() as conn:
                return store.quarantine_raw_event(
                    conn, "whatsapp", SETTINGS.wa_provider, body.decode("utf-8", "replace"), headers
                )

        try:
            event_id = await run_in_threadpool(keep)
        except Exception as exc:  # noqa: BLE001
            log.error("could not quarantine a whatsapp webhook: %s", type(exc).__name__)
            raise HTTPException(503, "temporarily unavailable")
        log.warning("whatsapp webhook signature did not verify; kept as quarantined raw event %s", event_id)
        return PlainTextResponse("ok")
    return await _accept(body, "whatsapp", SETTINGS.wa_provider, ok)


@app.get("/webhooks/instagram")
async def instagram_verify(request: Request):
    return _hub_challenge(request, SETTINGS.ig_verify_token)


@app.post("/webhooks/instagram")
async def instagram_webhook(request: Request):
    body = await request.body()
    ok = security.verify_meta_any(body, request.headers.get("x-hub-signature-256"), SETTINGS.ig_app_secrets)
    return await _accept(body, "instagram", "instagram", ok)


# -- the clock ------------------------------------------------------------------


@app.get("/api/cron/tick")
def cron_tick(authorization: Annotated[str | None, Header()] = None):
    expected = f"Bearer {SETTINGS.cron_secret}"
    if not SETTINGS.cron_secret or not secrets.compare_digest((authorization or "").encode(), expected.encode()):
        raise HTTPException(401, "not the scheduler")
    import httpx

    # The Instagram part of the tick (inbox poll, usernames) only runs when it
    # is handed a client: without one it was silently skipped on every tick.
    with db() as conn, httpx.Client(timeout=15) as http:
        result = tick(conn, SETTINGS, http=http)
    log.info("tick: %s", result)
    return result


def setup_missing(s: Settings) -> list[str]:
    """Names (never values) of settings the deployment still needs. A variable
    lost while editing Vercel's environment shows up here instead of as a
    feature that quietly does nothing."""
    required = {
        "CRON_SECRET": s.cron_secret,
        "CLERK_PUBLISHABLE_KEY": s.clerk_publishable_key,
        "CLERK_AUTHORIZED_PARTIES": s.clerk_authorized_parties,
        "VAPID_PUBLIC_KEY": s.vapid_public_key,
        "VAPID_PRIVATE_KEY": s.vapid_private_key,
        "WA_BUSINESS_NUMBERS": s.wa_business_numbers,
        "PUBLIC_BASE_URL": s.public_base_url,
    }
    if s.wa_provider in ("ycloud", "meta"):
        required["WA_SIGNING_SECRET"] = s.wa_signing_secret
    missing = [name for name, value in required.items() if not value]
    if not s.alerts_enabled:
        missing.append("ALERTS_ENABLED=true")
    if s.wa_signature_mode not in ("enforce", "quarantine"):
        missing.append("WA_SIGNATURE_MODE=enforce or quarantine")
    return missing


@app.get("/api/diag/instagram")
def diag_instagram(authorization: Annotated[str | None, Header()] = None):
    """What Meta says about the Instagram connection, using the deployed token:
    the account, its webhook subscription, and whether the Conversations API sees
    any chats. Protected by CRON_SECRET; returns no message text."""
    expected = f"Bearer {SETTINGS.cron_secret}"
    if not SETTINGS.cron_secret or not secrets.compare_digest((authorization or "").encode(), expected.encode()):
        raise HTTPException(401, "not allowed")
    import httpx

    s = SETTINGS
    if not s.ig_access_token:
        return {"error": "IG_ACCESS_TOKEN is not set"}

    def get(client, path, **params):
        r = client.get(f"{s.ig_graph_base}/{s.ig_api_version}/{path}", params={**params, "access_token": s.ig_access_token})
        body = r.json() if r.content else {}
        return {"status": r.status_code, "body": body if r.status_code == 200 else body.get("error", body)}

    tok = s.ig_access_token
    with httpx.Client(timeout=15) as c:
        ig = c.get(f"https://graph.instagram.com/{s.ig_api_version}/me", params={"fields": "user_id,username", "access_token": tok})
        out = {
            # The kind of token, not the token: IGAA... is an Instagram user
            # token (graph.instagram.com), EAA... a Facebook/system-user one.
            "token_shape": {
                "starts_with": tok[:4],
                "length": len(tok),
                "has_whitespace": any(ch.isspace() for ch in tok),
                # Changes whenever the token does, without showing it.
                "fingerprint": hashlib.sha256(tok.encode()).hexdigest()[:10],
                # Meta tokens are plain letters and digits; anything else
                # (a zero-width space, a quote, an ellipsis) breaks them.
                "unusual_characters": sorted({f"U+{ord(ch):04X} at {i}" for i, ch in enumerate(tok) if not ch.isascii() or not ch.isalnum()})[:10],
            },
            "as_instagram_token": {"status": ig.status_code, "body": ig.json() if ig.status_code == 200 else (ig.json() if ig.content else {}).get("error")},
            "configured_account_id": s.ig_account_id,
            "token_owner": get(c, "me", fields="id,name"),
            "account": get(c, s.ig_account_id, fields="id,username,name") if s.ig_account_id else None,
            "subscribed_apps": get(c, f"{s.ig_account_id}/subscribed_apps") if s.ig_account_id else None,
        }
        conv = get(c, f"{s.ig_account_id}/conversations", platform="instagram", fields="id,updated_time,participants")
        if conv["status"] == 200:
            data = conv["body"].get("data", [])
            conv["body"] = {
                "count": len(data),
                "latest": [
                    {"updated_time": d.get("updated_time"),
                     "participants": [p.get("username") for p in (d.get("participants") or {}).get("data", [])]}
                    for d in data[:5]
                ],
            }
        out["conversations"] = conv
        # Meta's own inspector, signed in as the app itself (app id | secret).
        app_id = "2277015856568648"  # the Stuffeez Watch app, from its dashboard URLs
        inspected = []
        for secret in s.ig_app_secrets:
            r = c.get(f"https://graph.facebook.com/{s.ig_api_version}/debug_token",
                      params={"input_token": tok, "access_token": f"{app_id}|{secret}"})
            body = r.json() if r.content else {}
            data = body.get("data", {})
            inspected.append({
                "status": r.status_code,
                "error": body.get("error", {}).get("message") if "error" in body else None,
                "is_valid": data.get("is_valid"),
                "type": data.get("type"),
                "app_id": data.get("app_id"),
                "expires_at": data.get("expires_at"),
                "scopes": data.get("scopes"),
                "granular_scopes": data.get("granular_scopes"),
                "token_error": (data.get("error") or {}).get("message"),
            })
        out["debug_token"] = inspected
    return out


@app.get("/api/diag/instagram/matrix")
def diag_instagram_matrix(authorization: Annotated[str | None, Header()] = None):
    """Try the deployed token every way Meta might want it (host, header or query,
    with or without appsecret_proof) against a few read-only paths, and report
    which combinations Meta accepts. Protected by CRON_SECRET."""
    expected = f"Bearer {SETTINGS.cron_secret}"
    if not SETTINGS.cron_secret or not secrets.compare_digest((authorization or "").encode(), expected.encode()):
        raise HTTPException(401, "not allowed")
    import hmac as _hmac

    import httpx

    s = SETTINGS
    tok = s.ig_access_token
    proofs = {"none": None}
    for i, sec in enumerate(s.ig_app_secrets):
        proofs[f"proof{i}"] = _hmac.new(sec.encode(), tok.encode(), hashlib.sha256).hexdigest()
    hosts = ["https://graph.facebook.com", "https://graph.instagram.com"]
    paths = ["me?fields=id,name", "112146861842929?fields=id,username,name", "me/accounts?fields=id,name,instagram_business_account"]
    results = []
    with httpx.Client(timeout=15) as c:
        for host in hosts:
            for path in paths:
                for how in ("query", "bearer"):
                    for pname, proof in proofs.items():
                        url = f"{host}/{s.ig_api_version}/{path}"
                        params, headers = {}, {}
                        if how == "query":
                            params["access_token"] = tok
                        else:
                            headers["Authorization"] = f"Bearer {tok}"
                        if proof:
                            params["appsecret_proof"] = proof
                        r = c.get(url, params=params, headers=headers)
                        body = r.json() if r.content else {}
                        results.append({
                            "host": host.split("//")[1], "path": path.split("?")[0], "auth": how, "proof": pname,
                            "status": r.status_code,
                            "ok": str(body)[:200] if r.status_code == 200 else None,
                            "error": (body.get("error") or {}).get("message") if r.status_code != 200 else None,
                        })
    return results


@app.get("/api/diag/instagram/probe")
def diag_instagram_probe(paths: str, authorization: Annotated[str | None, Header()] = None):
    """Read-only GETs on graph.facebook.com with the deployed token, for finding
    an account's API id. `paths` is separated by semicolons (fields use commas). Protected by CRON_SECRET."""
    expected = f"Bearer {SETTINGS.cron_secret}"
    if not SETTINGS.cron_secret or not secrets.compare_digest((authorization or "").encode(), expected.encode()):
        raise HTTPException(401, "not allowed")
    import httpx

    s = SETTINGS
    out = {}
    with httpx.Client(timeout=15) as c:
        for path in [p.strip() for p in paths.split(";") if p.strip()][:10]:
            r = c.get(f"https://graph.facebook.com/{s.ig_api_version}/{path}", params={"access_token": s.ig_access_token})
            body = r.json() if r.content else {}
            out[path] = {"status": r.status_code, "body": body if r.status_code == 200 else (body.get("error") or {}).get("message")}
    return out


@app.post("/api/diag/instagram/subscribe")
def diag_instagram_subscribe(account: str, authorization: Annotated[str | None, Header()] = None):
    """Subscribe an Instagram account (by its API id) to this app's webhook with
    the deployed token, and say which accounts the token can see. For setting up
    an account nobody is logged in to. Protected by CRON_SECRET."""
    expected = f"Bearer {SETTINGS.cron_secret}"
    if not SETTINGS.cron_secret or not secrets.compare_digest((authorization or "").encode(), expected.encode()):
        raise HTTPException(401, "not allowed")
    import httpx

    s = SETTINGS
    base = f"{s.ig_graph_base}/{s.ig_api_version}"
    params = {"access_token": s.ig_access_token}
    with httpx.Client(timeout=20) as c:
        def show(r):
            body = r.json() if r.content else {}
            return {"status": r.status_code, "body": body if r.status_code == 200 else body.get("error", body)}

        out = {
            "account": show(c.get(f"{base}/{account}", params={**params, "fields": "id,username,name"})),
            "subscribe": show(c.post(f"{base}/{account}/subscribed_apps",
                                     params={**params, "subscribed_fields": "messages,message_reactions,messaging_postbacks"})),
        }
        out["subscribed_apps_after"] = show(c.get(f"{base}/{account}/subscribed_apps", params=params))
    return out


@app.get("/healthz")
def healthz():
    try:
        with db() as conn:
            h = metrics.health(conn)
    except Exception:  # noqa: BLE001
        return JSONResponse({"database": "unavailable"}, status_code=503)
    beat = h["worker_beat"]
    ago = None if beat is None else int((store.utcnow() - beat).total_seconds())
    body = {
        "database": "ok",
        "tick_seconds_ago": ago,
        "pending": h["pending"],
        "failed": h["failed"],
        "quarantined": h["quarantined"],
        "signature_mode": SETTINGS.wa_signature_mode,
        "setup_missing": setup_missing(SETTINGS),
        "instagram_missing": instagram_missing(SETTINGS),
    }
    return JSONResponse(body, status_code=200 if ago is not None and ago < 180 else 503)


def instagram_missing(s: Settings) -> list[str]:
    """Instagram is optional, so its settings are listed apart: names only."""
    required = {
        "IG_VERIFY_TOKEN": s.ig_verify_token,
        "IG_APP_SECRETS": s.ig_app_secrets,
        "IG_ACCOUNT_ID": s.ig_account_id,
        "IG_ACCESS_TOKEN": s.ig_access_token,
    }
    return [name for name, value in required.items() if not value]


# -- the staff app's API ------------------------------------------------------------


def current_person(authorization: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    """Whoever holds a valid Clerk session. Their staff row is made on first sight."""
    try:
        claims = verifier().verify(bearer(authorization))
    except AuthError as exc:
        raise HTTPException(401, str(exc))
    with db() as conn:
        return team.ensure(conn, claims["sub"], SETTINGS.manager_clerk_ids)


def active_staff(person: Annotated[dict, Depends(current_person)]) -> dict[str, Any]:
    if person["status"] != "active":
        raise HTTPException(403, "waiting for a manager to approve this account")
    return person


def manager(person: Annotated[dict, Depends(active_staff)]) -> dict[str, Any]:
    if person["role"] != "manager":
        raise HTTPException(403, "managers only")
    return person


def _public(person: dict[str, Any]) -> dict[str, Any]:
    return {k: person[k] for k in ("clerk_user_id", "display_name", "role", "status", "alerts")}


@app.get("/api/me")
def me(person: Annotated[dict, Depends(current_person)]):
    return _public(person)


@app.post("/api/me")
def update_me(person: Annotated[dict, Depends(current_person)], payload: Annotated[dict, Body()]):
    with db() as conn:
        if isinstance(payload.get("display_name"), str):
            team.set_name(conn, person["clerk_user_id"], payload["display_name"])
        if isinstance(payload.get("alerts"), bool) and person["status"] == "active":
            team.set_alerts(conn, person["clerk_user_id"], payload["alerts"])
        fresh = conn.execute("select * from staff where clerk_user_id = %s", (person["clerk_user_id"],)).fetchone()
    return _public(fresh)


@app.get("/api/summary")
def summary(person: Annotated[dict, Depends(active_staff)], days: int = 7):
    days = days if days in (1, 7, 30, 90) else 7
    now = store.utcnow()
    with db() as conn:
        s = shop_settings.effective(conn, SETTINGS)
        waiting = metrics.waiting(conn, s, now)
        stats = metrics.response_stats(conn, s, now - timedelta(days=days), now, "live")
        baseline = metrics.response_stats(conn, s, now - timedelta(days=3650), now, "history")
        daily = metrics.daily(conn, s, now, days=max(days, 7))
        health = metrics.health(conn)

    def row(w):
        phone = w.phone if w.channel == "whatsapp" else None
        return {
            "conversation_id": w.conversation_id,
            "channel": w.channel,
            "label": w.label,
            "waiting_since": w.waiting_since,
            "business_waited_seconds": w.business_waited,
            "wall_waited_seconds": w.wall_waited,
            "unanswered": w.unanswered,
            "breached": w.breached,
            "alerted": list(w.alerted),
            "status": w.status,
            "name": w.name,
            "phone": w.phone,
            "preview": w.preview,
            "acked_by": w.acked_by,
            "acked_at": w.acked_at,
            # Opens the chat in the WhatsApp (Business) app on the phone.
            "open_url": f"https://wa.me/{phone}" if phone else None,
        }

    return {
        "generated_at": now,
        "days": days,
        "thresholds": {
            "staff_seconds": s.sla_staff_seconds,
            "manager_seconds": s.sla_manager_seconds,
            "repeat_every_seconds": s.repeat_every_seconds,
            "loud_after_seconds": s.loud_after_seconds,
        },
        "waiting": [row(w) for w in waiting if w.status == "live"],
        "given_up": [row(w) for w in waiting if w.status != "live"][:50],
        "response_times": stats,
        "baseline": baseline,
        "daily": daily,
        "health": {
            "last_whatsapp": health["last_whatsapp"],
            "last_instagram": health["last_instagram"],
            "tick": health["worker_beat"],
            "pending": health["pending"],
            "failed": health["failed"],
            "history_progress": health["history_progress"],
            "history_messages": health["history_messages"],
            "urgent_events": [{"kind": e["kind"], "received_at": e["received_at"]} for e in health["urgent_events"]],
            # Only managers can act on it, so only they are shown it.
            "setup_missing": setup_missing(s) if person["role"] == "manager" else [],
        },
    }


@app.post("/api/conversations/{conversation_id}/dismiss")
def dismiss(conversation_id: int, person: Annotated[dict, Depends(active_staff)]):
    with db() as conn:
        done = store.dismiss(conn, conversation_id, shop_settings.effective(conn, SETTINGS).hours)
    log.info("conversation %s marked handled by %s: %s", conversation_id, person["clerk_user_id"], done)
    return {"dismissed": done}


@app.post("/api/push/subscribe")
def push_subscribe(
    person: Annotated[dict, Depends(active_staff)],
    subscription: Annotated[dict, Body()],
    user_agent: Annotated[str | None, Header()] = None,
):
    try:
        with db() as conn:
            team.save_subscription(conn, person["clerk_user_id"], subscription, user_agent)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"subscribed": True}


@app.post("/api/push/unsubscribe")
def push_unsubscribe(person: Annotated[dict, Depends(current_person)], payload: Annotated[dict, Body()]):
    with db() as conn:
        team.delete_subscription(conn, person["clerk_user_id"], str(payload.get("endpoint") or ""))
    return {"subscribed": False}


@app.post("/api/push/test")
def push_test(person: Annotated[dict, Depends(active_staff)]):
    if not (SETTINGS.vapid_private_key and SETTINGS.vapid_public_key):
        raise HTTPException(503, "VAPID keys are not set on the server")
    with db() as conn:
        sender = WebPushSender(conn, SETTINGS.vapid_private_key, SETTINGS.vapid_subject, only_user=person["clerk_user_id"])
        try:
            n = sender.send(AlertBatch(kind="staff", title="Test alert", lines=("Notifications work on this phone.",)))
        except RuntimeError as exc:
            raise HTTPException(409, str(exc))
    return {"delivered": n}


@app.get("/api/team")
def team_list(person: Annotated[dict, Depends(manager)]):
    with db() as conn:
        return {"members": team.members(conn), "me": person["clerk_user_id"]}


@app.post("/api/team/{clerk_user_id}")
def team_decide(clerk_user_id: str, person: Annotated[dict, Depends(manager)], payload: Annotated[dict, Body()]):
    action = str(payload.get("action") or "")
    if action not in ("approve-staff", "approve-manager", "remove"):
        raise HTTPException(400, "unknown action")
    with db() as conn:
        ok = team.decide(conn, clerk_user_id, action, by=person["clerk_user_id"])
    if not ok:
        raise HTTPException(409, "not changed (you cannot remove or demote yourself)")
    return {"ok": True}


# -- the staff app itself -------------------------------------------------------


@app.get("/app-config.js")
def app_config():
    s = SETTINGS
    config = {
        "clerkPublishableKey": s.clerk_publishable_key,
        "clerkFrontendApi": frontend_api(s.clerk_publishable_key) if s.clerk_publishable_key else "",
        "vapidPublicKey": s.vapid_public_key,
        "businessTz": s.business_tz,
    }
    return Response("window.CHATWATCH = " + json.dumps(config) + ";\n", media_type="text/javascript", headers=NO_CACHE)


def _asset_version() -> str:
    """A hash of the app's script and styles: a new deploy changes the URLs,
    so phones fetch the new files instead of a cached old one."""
    h = hashlib.sha256()
    for path in sorted(STATIC.glob("*.js")) + sorted(STATIC.glob("*.css")):
        h.update(path.read_bytes())
    return h.hexdigest()[:10]


INDEX_HTML = (STATIC / "index.html").read_text(encoding="utf-8").replace("{{v}}", _asset_version())


@app.get("/")
def index():
    return HTMLResponse(INDEX_HTML, headers=NO_CACHE)


@app.get("/sw.js")
def service_worker():
    # Served from the root so it controls the whole app; never cached, so a
    # change reaches phones on their next visit.
    return FileResponse(STATIC / "sw.js", media_type="text/javascript", headers={**NO_CACHE, "Service-Worker-Allowed": "/"})


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


from . import web_more  # noqa: E402

web_more.register(app, db, lambda: SETTINGS, active_staff, manager)

from . import texnity  # noqa: E402

texnity.register(app, db, lambda: SETTINGS, manager)

from . import web_speed  # noqa: E402

web_speed.register(app, db, lambda: SETTINGS, active_staff, manager)

from . import fastclock  # noqa: E402

fastclock.register(app, db, lambda: SETTINGS)

from .replies import web as replies_web  # noqa: E402

replies_web.register(app, db, lambda: SETTINGS, active_staff, manager)
