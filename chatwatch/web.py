"""uvicorn chatwatch.web:app — webhook receivers, the dashboard, health.

A webhook request does three things and nothing else: check the signature on
the raw bytes, store the parsed body as a raw event, answer 200. The history
import can arrive as many 3 MB posts within minutes and providers give up on
an endpoint that takes more than ~5 seconds, so all normalising, de-duplicating
and state-keeping happens in the worker. If the database cannot take the row
the answer is 503, so the provider retries (Meta for up to 7 days, YCloud for
about 6 hours) rather than the message being lost.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates

from . import metrics, security, store
from .alerts import human_duration
from .config import Settings
from .db import make_pool, migrate

log = logging.getLogger("chatwatch.web")

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
TEMPLATES.env.filters["dur"] = lambda s: "—" if s is None else human_duration(int(s))


class State:
    settings: Settings
    pool: Any


state = State()


@asynccontextmanager
async def lifespan(app: FastAPI):
    state.settings = Settings.from_env()
    logging.basicConfig(level=state.settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    migrate(state.settings.database_url)
    state.pool = make_pool(state.settings.database_url)
    TEMPLATES.env.filters["local"] = lambda dt, fmt="%a %d %b %H:%M": "—" if dt is None else dt.astimezone(state.settings.hours.tz).strftime(fmt)
    yield
    state.pool.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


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


async def _accept(request: Request, channel: str, provider: str, authorised: bool) -> PlainTextResponse:
    body = await request.body()
    if not authorised:
        # Never log the body: it is somebody's message.
        log.warning("%s webhook rejected: bad or missing signature (%d bytes)", channel, len(body))
        raise HTTPException(401, "invalid signature")
    try:
        payload = json.loads(body)
    except ValueError:
        raise HTTPException(400, "body is not JSON")

    def insert() -> int:
        with state.pool.connection() as conn:
            return store.insert_raw_event(conn, channel, provider, payload)

    try:
        event_id = await run_in_threadpool(insert)
    except Exception as exc:  # noqa: BLE001
        log.error("could not store %s webhook, asking the sender to retry: %s", channel, type(exc).__name__)
        raise HTTPException(503, "temporarily unavailable")
    log.info("%s webhook stored as raw event %s (%d bytes)", channel, event_id, len(body))
    return PlainTextResponse("ok")


@app.get("/webhooks/whatsapp")
async def whatsapp_verify(request: Request):
    return _hub_challenge(request, state.settings.wa_verify_token)


@app.post("/webhooks/whatsapp")
async def whatsapp_webhook(request: Request):
    s = state.settings
    body = await request.body()
    return await _accept(request, "whatsapp", s.wa_provider, whatsapp_authorised(request.headers, body, s))


@app.get("/webhooks/instagram")
async def instagram_verify(request: Request):
    return _hub_challenge(request, state.settings.ig_verify_token)


@app.post("/webhooks/instagram")
async def instagram_webhook(request: Request):
    body = await request.body()
    ok = security.verify_meta_any(body, request.headers.get("x-hub-signature-256"), state.settings.ig_app_secrets)
    return await _accept(request, "instagram", "instagram", ok)


# -- health ---------------------------------------------------------------------


@app.get("/healthz")
async def healthz():
    def check() -> dict:
        with state.pool.connection() as conn:
            h = metrics.health(conn)
        now = store.utcnow()
        beat = h["worker_beat"]
        return {
            "database": "ok",
            "worker_seconds_ago": None if beat is None else int((now - beat).total_seconds()),
            "pending": h["pending"],
            "failed": h["failed"],
        }

    try:
        body = await run_in_threadpool(check)
    except Exception:  # noqa: BLE001
        return JSONResponse({"database": "unavailable"}, status_code=503)
    ok = body["worker_seconds_ago"] is not None and body["worker_seconds_ago"] < 120
    return JSONResponse(body, status_code=200 if ok else 503)


# -- dashboard ------------------------------------------------------------------

basic = HTTPBasic(realm="chatwatch")


def require_user(creds: Annotated[HTTPBasicCredentials, Depends(basic)]) -> str:
    s = state.settings
    if not s.dashboard_password:
        raise HTTPException(503, "Set DASHBOARD_PASSWORD to open the dashboard.")
    user_ok = secrets.compare_digest(creds.username.encode(), s.dashboard_user.encode())
    pass_ok = secrets.compare_digest(creds.password.encode(), s.dashboard_password.encode())
    if not (user_ok and pass_ok):
        raise HTTPException(401, "wrong user or password", headers={"WWW-Authenticate": 'Basic realm="chatwatch"'})
    return creds.username


def form_token(conversation_id: int) -> str:
    """Ties a dismiss form to this server's password, so another site cannot post one."""
    key = state.settings.dashboard_password.encode()
    return hmac.new(key, f"dismiss:{conversation_id}".encode(), hashlib.sha256).hexdigest()[:32]


def dashboard_data(days: int) -> dict[str, Any]:
    s = state.settings
    now = store.utcnow()
    since = now - timedelta(days=days)
    far_past = now - timedelta(days=3650)
    with state.pool.connection() as conn:
        waiting = metrics.waiting(conn, s, now)
        return {
            "now": now,
            "days": days,
            "live": [w for w in waiting if w.status == "live"],
            "given_up": [w for w in waiting if w.status != "live"],
            "stats": metrics.response_stats(conn, s, since, now, "live"),
            "baseline": metrics.response_stats(conn, s, far_past, now, "history"),
            "daily": metrics.daily(conn, s, now, days=max(days, 14)),
            "health": metrics.health(conn),
            "settings": s,
        }


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request, user: Annotated[str, Depends(require_user)], days: int = 7):
    days = days if days in (1, 7, 30, 90) else 7
    data = await run_in_threadpool(dashboard_data, days)
    data["token_for"] = form_token
    return TEMPLATES.TemplateResponse(request, "dashboard.html", data)


@app.post("/conversations/{conversation_id}/dismiss")
async def dismiss(
    request: Request,
    conversation_id: int,
    user: Annotated[str, Depends(require_user)],
    token: Annotated[str, Form()],
):
    if not secrets.compare_digest(token, form_token(conversation_id)):
        raise HTTPException(403, "stale or forged form")

    def run() -> bool:
        with state.pool.connection() as conn:
            return store.dismiss(conn, conversation_id, state.settings.hours)

    await run_in_threadpool(run)
    log.info("conversation %s dismissed from the dashboard by %s", conversation_id, user)
    return RedirectResponse("/", status_code=303)


@app.get("/api/summary")
async def api_summary(user: Annotated[str, Depends(require_user)], days: int = 7):
    """The same figures as the dashboard, as JSON — the contract the retail
    system (or a phone app) reads. Labels are masked as in alerts."""
    data = await run_in_threadpool(dashboard_data, days if days in (1, 7, 30, 90) else 7)

    def row(w):
        return {
            "conversation_id": w.conversation_id,
            "channel": w.channel,
            "label": w.label,
            "waiting_since": w.waiting_since.isoformat(),
            "business_waited_seconds": w.business_waited,
            "breached": w.breached,
            "alerted": list(w.alerted),
        }

    # FastAPI's encoder turns dates and numerics into JSON.
    return {
        "generated_at": data["now"],
        "waiting": [row(w) for w in data["live"]],
        "given_up": len(data["given_up"]),
        "response_times": data["stats"],
        "baseline": data["baseline"],
        "daily": data["daily"],
    }
