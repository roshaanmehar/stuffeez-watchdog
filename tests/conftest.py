import base64
import os
import time
from dataclasses import replace
from pathlib import Path

# Before anything imports chatwatch.web: a developer's real .env (with the
# production Supabase URL) must never reach a test.
os.environ["CHATWATCH_NO_DOTENV"] = "1"

import jwt  # noqa: E402
import psycopg  # noqa: E402
import pytest  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402

from chatwatch.config import Settings  # noqa: E402
from chatwatch.db import connect, migrate  # noqa: E402

def _test_db_url() -> str:
    """TEST_DATABASE_URL, else the one in this checkout's git-ignored .env.test
    (each lane worktree has its own database, so three suites can run at once
    without wiping each other), else the shared default."""
    if os.environ.get("TEST_DATABASE_URL"):
        return os.environ["TEST_DATABASE_URL"]
    lane_file = Path(__file__).resolve().parent.parent / ".env.test"
    if lane_file.exists():
        for line in lane_file.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == "TEST_DATABASE_URL" and value.strip():
                return value.strip()
    return "postgresql://chatwatch:chatwatch@127.0.0.1:5434/chatwatch_test"


TEST_DB = _test_db_url()

FAKE_FAPI = "clerk.example.test"
FAKE_PK = "pk_test_" + base64.b64encode((FAKE_FAPI + "$").encode()).decode().rstrip("=")
APP_ORIGIN = "https://watch.example.test"

BASE_ENV = {
    "DATABASE_URL": TEST_DB,
    "WA_PROVIDER": "360dialog",
    "WA_WEBHOOK_TOKEN": "test-token",
    "WA_BUSINESS_NUMBERS": "923000000001",
    "IG_APP_SECRETS": "meta-secret,ig-secret",
    "IG_VERIFY_TOKEN": "ig-verify",
    "WA_VERIFY_TOKEN": "wa-verify",
    "BUSINESS_HOURS": "mon-sun 10:00-22:00",
    "ALERTS_ENABLED": "false",
    "SILENCE_ALERT_HOURS": "0",
    "CLERK_PUBLISHABLE_KEY": FAKE_PK,
    "CLERK_AUTHORIZED_PARTIES": APP_ORIGIN,
    "MANAGER_CLERK_IDS": "user_boss",
    "CRON_SECRET": "cron-secret",
    "VAPID_PUBLIC_KEY": "test-public",
    "VAPID_PRIVATE_KEY": "test-private",
}


@pytest.fixture
def env(monkeypatch):
    for k, v in BASE_ENV.items():
        monkeypatch.setenv(k, v)
    return monkeypatch


@pytest.fixture
def settings(env):
    return Settings.from_env()


def with_hours(settings: Settings, spec: str) -> Settings:
    return replace(settings, business_hours_spec=spec)


@pytest.fixture
def db():
    """A clean schema per test. Skips when no PostgreSQL is reachable."""
    try:
        conn = connect(TEST_DB)
    except psycopg.OperationalError:
        pytest.skip("no PostgreSQL at TEST_DATABASE_URL (docker compose up -d db)")
    conn.execute("drop schema public cascade")
    conn.execute("create schema public")
    migrate(TEST_DB)
    yield conn
    conn.close()


class FakeClerk:
    """Signs session tokens the way Clerk does (RS256, iss = frontend API),
    with a key of our own, and plays Clerk's JWKS endpoint for the verifier."""

    def __init__(self):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def get_signing_key_from_jwt(self, token):
        return type("Key", (), {"key": self.key.public_key()})()

    def token(self, sub, azp=APP_ORIGIN, iss="https://" + FAKE_FAPI, ttl=60, key=None, **extra):
        now = int(time.time())
        claims = {"sub": sub, "iss": iss, "azp": azp, "iat": now, "nbf": now, "exp": now + ttl, "sid": "sess_1", **extra}
        return jwt.encode(claims, key or self.key, algorithm="RS256")

    def auth(self, sub, **kw):
        return {"Authorization": "Bearer " + self.token(sub, **kw)}


@pytest.fixture
def fake_clerk():
    return FakeClerk()
