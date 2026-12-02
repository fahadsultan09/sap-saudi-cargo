"""Server-side sessions, as SAP's App Router keeps them: the browser only holds a session id."""

from __future__ import annotations

import json
import secrets
import sqlite3
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Protocol

from .provider import LoginRequest, Principal, TokenSet

LOGIN_REQUEST_TTL_SECONDS = 600
SESSION_TTL_SECONDS = 36000


@dataclass
class Session:
    id: str
    tokens: TokenSet
    principal: Principal


class SessionStore(Protocol):
    def create(self, tokens: TokenSet, principal: Principal) -> Session: ...

    def get(self, session_id: str) -> Session | None: ...

    def update(self, session: Session) -> None: ...

    def delete(self, session_id: str) -> Session | None: ...

    def save_login(self, request: LoginRequest) -> None: ...

    def take_login(self, state: str) -> LoginRequest | None: ...


class MemorySessionStore:
    """In-memory store used by isolated unit tests."""

    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}
        self._logins: dict[str, tuple[float, LoginRequest]] = {}

    def create(self, tokens: TokenSet, principal: Principal) -> Session:
        session = Session(secrets.token_urlsafe(32), tokens, principal)
        self._sessions[session.id] = session
        return session

    def get(self, session_id: str) -> Session | None:
        return self._sessions.get(session_id)

    def update(self, session: Session) -> None:
        if session.id in self._sessions:
            self._sessions[session.id] = session

    def delete(self, session_id: str) -> Session | None:
        return self._sessions.pop(session_id, None)

    def save_login(self, request: LoginRequest) -> None:
        now = time.time()
        self._logins = {
            state: entry for state, entry in self._logins.items() if entry[0] > now
        }
        self._logins[request.state] = (now + LOGIN_REQUEST_TTL_SECONDS, request)

    def take_login(self, state: str) -> LoginRequest | None:
        entry = self._logins.pop(state, None)
        return entry[1] if entry and entry[0] > time.time() else None


class SqliteSessionStore:
    """SQLite-backed session and OIDC PKCE state store so restarts do not drop active logins."""

    def __init__(self, db_path: Path, session_ttl_seconds: int = SESSION_TTL_SECONDS) -> None:
        self.db_path = db_path
        self.session_ttl_seconds = session_ttl_seconds
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    tokens_json TEXT NOT NULL,
                    principal_json TEXT NOT NULL,
                    expires_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS login_requests (
                    state TEXT PRIMARY KEY,
                    request_json TEXT NOT NULL,
                    expires_at REAL NOT NULL
                );
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    @staticmethod
    def _serialize_session(session: Session) -> tuple[str, str]:
        principal_data = asdict(session.principal)
        principal_data["roles"] = list(session.principal.roles)
        return json.dumps(asdict(session.tokens)), json.dumps(principal_data)

    @staticmethod
    def _deserialize_session(session_id: str, tokens_json: str, principal_json: str) -> Session:
        tokens = TokenSet(**json.loads(tokens_json))
        raw_p = json.loads(principal_json)
        principal = Principal(
            user_id=raw_p["user_id"],
            name=raw_p["name"],
            email=raw_p.get("email"),
            roles=tuple(raw_p.get("roles") or ()),
        )
        return Session(id=session_id, tokens=tokens, principal=principal)

    def create(self, tokens: TokenSet, principal: Principal) -> Session:
        session = Session(secrets.token_urlsafe(32), tokens, principal)
        tokens_json, principal_json = self._serialize_session(session)
        now = time.time()
        with self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
            conn.execute(
                "INSERT INTO sessions(id, tokens_json, principal_json, expires_at) VALUES (?, ?, ?, ?)",
                (session.id, tokens_json, principal_json, now + self.session_ttl_seconds),
            )
        return session

    def get(self, session_id: str) -> Session | None:
        if not session_id:
            return None
        now = time.time()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT tokens_json, principal_json, expires_at FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                return None
            if row["expires_at"] <= now:
                conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
                return None
            return self._deserialize_session(session_id, row["tokens_json"], row["principal_json"])

    def update(self, session: Session) -> None:
        tokens_json, principal_json = self._serialize_session(session)
        with self._connect() as conn:
            conn.execute(
                "UPDATE sessions SET tokens_json = ?, principal_json = ?, expires_at = ? WHERE id = ?",
                (tokens_json, principal_json, time.time() + self.session_ttl_seconds, session.id),
            )

    def delete(self, session_id: str) -> Session | None:
        if not session_id:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT tokens_json, principal_json FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            if row is None:
                return None
            return self._deserialize_session(session_id, row["tokens_json"], row["principal_json"])

    def save_login(self, request: LoginRequest) -> None:
        now = time.time()
        with self._connect() as conn:
            conn.execute("DELETE FROM login_requests WHERE expires_at <= ?", (now,))
            conn.execute(
                "INSERT OR REPLACE INTO login_requests(state, request_json, expires_at) VALUES (?, ?, ?)",
                (request.state, json.dumps(asdict(request)), now + LOGIN_REQUEST_TTL_SECONDS),
            )

    def take_login(self, state: str) -> LoginRequest | None:
        if not state:
            return None
        now = time.time()
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT request_json, expires_at FROM login_requests WHERE state = ?",
                (state,),
            ).fetchone()
            conn.execute("DELETE FROM login_requests WHERE state = ?", (state,))
            conn.commit()
            if row is None or row["expires_at"] <= now:
                return None
            return LoginRequest(**json.loads(row["request_json"]))
