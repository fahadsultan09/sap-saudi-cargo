"""In-app notifications for first-approval assignment and related case events."""

from __future__ import annotations

import uuid
from typing import Any

from .db import dumps, loads, now


def create_notification(
    conn,
    *,
    recipient: str,
    kind: str,
    title: str,
    body: str = "",
    case_id: str | None = None,
    payload: dict[str, Any] | None = None,
) -> str | None:
    """Insert a notification for one user. Returns the id, or None when recipient is blank."""
    user = (recipient or "").strip()
    if not user:
        return None
    note_id = str(uuid.uuid4())
    stamp = now()
    conn.execute(
        """
        INSERT INTO notifications(
          id, recipient, case_id, kind, title, body, payload_json, read_at, created_at
        ) VALUES(?,?,?,?,?,?,?,?,?)
        """,
        (
            note_id,
            user,
            case_id,
            kind,
            title,
            body or "",
            dumps(payload or {}),
            None,
            stamp,
        ),
    )
    return note_id


def resolve_case_notifications(conn, case_id: str, kinds: tuple[str, ...] | None = None) -> int:
    """Mark unread notifications for a case as read (e.g. after a decision)."""
    stamp = now()
    if kinds:
        placeholders = ",".join("?" * len(kinds))
        cur = conn.execute(
            f"""
            UPDATE notifications
               SET read_at=?
             WHERE case_id=? AND read_at IS NULL AND kind IN ({placeholders})
            """,
            (stamp, case_id, *kinds),
        )
    else:
        cur = conn.execute(
            """
            UPDATE notifications
               SET read_at=?
             WHERE case_id=? AND read_at IS NULL
            """,
            (stamp, case_id),
        )
    return cur.rowcount


def list_notifications(
    conn,
    recipient: str,
    *,
    unread_only: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    user = (recipient or "").strip()
    where = "WHERE lower(recipient)=lower(?)"
    args: list[Any] = [user]
    if unread_only:
        where += " AND read_at IS NULL"
    total = conn.execute(
        f"SELECT COUNT(*) n FROM notifications {where}", args
    ).fetchone()["n"]
    rows = conn.execute(
        f"""
        SELECT id, recipient, case_id, kind, title, body, payload_json, read_at, created_at
          FROM notifications
          {where}
         ORDER BY created_at DESC
         LIMIT ? OFFSET ?
        """,
        (*args, limit, offset),
    ).fetchall()
    items = [
        {
            "id": r["id"],
            "recipient": r["recipient"],
            "case_id": r["case_id"],
            "kind": r["kind"],
            "title": r["title"],
            "body": r["body"],
            "payload": loads(r["payload_json"], {}),
            "read_at": r["read_at"],
            "created_at": r["created_at"],
            "unread": r["read_at"] is None,
        }
        for r in rows
    ]
    return items, total


def unread_count(conn, recipient: str) -> int:
    user = (recipient or "").strip()
    if not user:
        return 0
    return conn.execute(
        "SELECT COUNT(*) n FROM notifications WHERE lower(recipient)=lower(?) AND read_at IS NULL",
        (user,),
    ).fetchone()["n"]


def mark_read(conn, note_id: str, recipient: str) -> bool:
    stamp = now()
    cur = conn.execute(
        """
        UPDATE notifications
           SET read_at=?
         WHERE id=? AND lower(recipient)=lower(?) AND read_at IS NULL
        """,
        (stamp, note_id, recipient),
    )
    return cur.rowcount > 0


def mark_all_read(conn, recipient: str) -> int:
    stamp = now()
    cur = conn.execute(
        """
        UPDATE notifications
           SET read_at=?
         WHERE lower(recipient)=lower(?) AND read_at IS NULL
        """,
        (stamp, recipient),
    )
    return cur.rowcount
