import os
from dataclasses import replace

import psycopg
import pytest

from chatwatch.config import Settings
from chatwatch.db import connect, migrate

TEST_DB = os.environ.get("TEST_DATABASE_URL", "postgresql://chatwatch:chatwatch@127.0.0.1:5434/chatwatch_test")

BASE_ENV = {
    "DATABASE_URL": TEST_DB,
    "WA_PROVIDER": "360dialog",
    "WA_WEBHOOK_TOKEN": "test-token",
    "WA_BUSINESS_NUMBERS": "923000000001",
    "IG_APP_SECRETS": "meta-secret,ig-secret",
    "IG_VERIFY_TOKEN": "ig-verify",
    "WA_VERIFY_TOKEN": "wa-verify",
    "BUSINESS_HOURS": "mon-sun 10:00-22:00",
    "DASHBOARD_PASSWORD": "pw",
    "ALERTS_ENABLED": "false",
    "SILENCE_ALERT_HOURS": "0",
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
