"""Who may use the staff app, and where their notifications go.

A person signs in with their Clerk account (the retail system's). The first
time, a 'pending' row is made; a manager approves it in the app as staff or
manager. People listed in MANAGER_CLERK_IDS are made active managers on sign-in,
which is how the first manager exists.
"""

from __future__ import annotations

from typing import Any

import psycopg

ROLES = ("staff", "manager")


def ensure(conn: psycopg.Connection, clerk_user_id: str, bootstrap_managers: tuple[str, ...] = ()) -> dict[str, Any]:
    if clerk_user_id in bootstrap_managers:
        row = conn.execute(
            "insert into staff (clerk_user_id, role, status, approved_by, approved_at)"
            " values (%s, 'manager', 'active', 'MANAGER_CLERK_IDS', now())"
            " on conflict (clerk_user_id) do update set role = 'manager', status = 'active'"
            " returning *",
            (clerk_user_id,),
        ).fetchone()
        return row
    row = conn.execute(
        "insert into staff (clerk_user_id) values (%s) on conflict (clerk_user_id) do nothing returning *",
        (clerk_user_id,),
    ).fetchone()
    return row or conn.execute("select * from staff where clerk_user_id = %s", (clerk_user_id,)).fetchone()


def set_name(conn: psycopg.Connection, clerk_user_id: str, name: str) -> None:
    conn.execute("update staff set display_name = %s where clerk_user_id = %s", (name.strip()[:80] or None, clerk_user_id))


def set_alerts(conn: psycopg.Connection, clerk_user_id: str, on: bool) -> None:
    conn.execute("update staff set alerts = %s where clerk_user_id = %s", (on, clerk_user_id))


def members(conn: psycopg.Connection) -> list[dict[str, Any]]:
    return conn.execute(
        "select s.clerk_user_id, s.display_name, s.role, s.status, s.alerts, s.first_seen_at,"
        " (select count(*) from push_subscriptions p where p.clerk_user_id = s.clerk_user_id) as devices"
        " from staff s where s.status <> 'removed'"
        " order by s.status desc, s.role desc, s.display_name nulls last"
    ).fetchall()


def decide(conn: psycopg.Connection, clerk_user_id: str, action: str, by: str) -> bool:
    """approve-staff | approve-manager | remove. A manager cannot remove or demote themself,
    so the last manager cannot lock everybody out by accident."""
    if clerk_user_id == by and action != "approve-manager":
        return False
    if action in ("approve-staff", "approve-manager"):
        role = action.split("-", 1)[1]
        cur = conn.execute(
            "update staff set role = %s, status = 'active', approved_by = %s, approved_at = now()"
            " where clerk_user_id = %s",
            (role, by, clerk_user_id),
        )
        return cur.rowcount == 1
    if action == "remove":
        with conn.transaction():
            conn.execute("delete from push_subscriptions where clerk_user_id = %s", (clerk_user_id,))
            cur = conn.execute("update staff set status = 'removed' where clerk_user_id = %s", (clerk_user_id,))
        return cur.rowcount == 1
    raise ValueError(f"unknown action {action!r}")


def save_subscription(conn: psycopg.Connection, clerk_user_id: str, sub: dict[str, Any], user_agent: str | None) -> None:
    keys = sub.get("keys") or {}
    endpoint, p256dh, auth = sub.get("endpoint"), keys.get("p256dh"), keys.get("auth")
    if not (isinstance(endpoint, str) and endpoint.startswith("https://") and p256dh and auth):
        raise ValueError("not a Web Push subscription")
    conn.execute(
        "insert into push_subscriptions (clerk_user_id, endpoint, p256dh, auth, user_agent)"
        " values (%s, %s, %s, %s, %s)"
        " on conflict (endpoint) do update set clerk_user_id = excluded.clerk_user_id,"
        " p256dh = excluded.p256dh, auth = excluded.auth, user_agent = excluded.user_agent, failures = 0",
        (clerk_user_id, endpoint, p256dh, auth, (user_agent or "")[:200]),
    )


def delete_subscription(conn: psycopg.Connection, clerk_user_id: str, endpoint: str) -> None:
    conn.execute("delete from push_subscriptions where clerk_user_id = %s and endpoint = %s", (clerk_user_id, endpoint))
