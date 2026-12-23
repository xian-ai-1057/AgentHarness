"""非互動應用的身分和請求去重。金鑰僅能執行一個已核准的發布版本。"""

import dataclasses
import hashlib
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import closing
from typing import Any

from harness.web import accounts
from harness.web import audit
from harness.web import releases

_SCHEMA = """
CREATE TABLE IF NOT EXISTS service_apps (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    token_hash TEXT UNIQUE NOT NULL,
    release_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    can_cancel INTEGER NOT NULL,
    expires REAL NOT NULL,
    revoked REAL
);
CREATE TABLE IF NOT EXISTS service_runs (
    app_id TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    session_id TEXT NOT NULL UNIQUE,
    PRIMARY KEY (app_id, request_hash)
);
"""
# 復原舊版會更換 revision，之前簽發的金鑰不會跟著復活。
_LIVE = """
    SELECT a.*,r.group_id FROM service_apps a
    JOIN agent_releases r ON a.release_id=r.id AND a.revision=r.revision
    JOIN access_groups g ON g.id=r.group_id
    WHERE a.revoked IS NULL AND a.expires>? AND r.status='published'
"""
PREFIX = "svc_"


@dataclasses.dataclass(frozen=True, kw_only=True)
class ServiceUser(accounts.User):
    group_id: str
    agent: str
    expires: float
    can_cancel: bool


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _identity(row: sqlite3.Row) -> ServiceUser:
    return ServiceUser(
        id=row["id"],
        username="app:" + row["id"],
        display_name=row["name"],
        role="member",
        group_id=row["group_id"],
        agent=releases.PREFIX + row["release_id"],
        expires=row["expires"],
        can_cancel=bool(row["can_cancel"]),
    )


class ServiceStore:
    def __init__(self, log: audit.AuditLog):
        self.log = log
        with closing(self._connect()) as db:
            db.executescript(_SCHEMA)

    def _connect(self):
        db = sqlite3.connect(self.log.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        return db

    def _transaction(self):
        return accounts._Transaction(self._connect())

    def issue(
        self, actor: accounts.User, body: dict[str, Any], address: str
    ) -> dict[str, Any]:
        name = body.get("name")
        rid = body.get("releaseId")
        days = body.get("days")
        cancel = body.get("canCancel", False)
        if (
            not isinstance(name, str)
            or not 1 <= len(name.strip()) <= 64
            or not name.isprintable()
        ):
            raise accounts.AccountError("請填寫 1 到 64 個字的應用名稱。")
        if type(days) is not int or not 1 <= days <= 90:
            raise accounts.AccountError("有效期限為 1 到 90 天。")
        if not isinstance(rid, str) or not isinstance(cancel, bool):
            raise accounts.AccountError("請指定發布版本及取消權限。")
        app_id = PREFIX + uuid.uuid4().hex
        token = "ah_" + secrets.token_urlsafe(32)
        expires = time.time() + days * 86400
        with self._transaction() as db:
            row = db.execute(
                """SELECT r.revision FROM agent_releases r
                JOIN access_groups g ON g.id=r.group_id
                WHERE r.id=? AND r.status='published'""",
                (rid,),
            ).fetchone()
            if (
                not row
                or type(body.get("revision")) is not int
                or row["revision"] != body["revision"]
            ):
                raise accounts.AccountError(
                    "發布狀態已變更，請重新整理後再簽發。", 409
                )
            db.execute(
                """INSERT INTO service_apps
                (id,name,token_hash,release_id,revision,can_cancel,expires)
                VALUES(?,?,?,?,?,?,?)""",
                (
                    app_id,
                    name.strip(),
                    _digest(token),
                    rid,
                    row["revision"],
                    cancel,
                    expires,
                ),
            )
            self.log.record_in(
                db,
                "service.issue",
                actor=actor,
                target=app_id,
                address=address,
                detail={"release": rid, "days": days, "canCancel": cancel},
            )
        return {"id": app_id, "token": token, "expiresAt": expires * 1000}

    def list_apps(self) -> list[dict[str, Any]]:
        with closing(self._connect()) as db:
            rows = db.execute("""SELECT a.id,a.name,a.release_id,
                a.can_cancel,a.expires,
                a.revoked, r.status,r.revision=a.revision AS current,
                g.id AS audience FROM service_apps a
                LEFT JOIN agent_releases r ON r.id=a.release_id
                LEFT JOIN access_groups g ON g.id=r.group_id
                ORDER BY a.rowid DESC""").fetchall()
        now = time.time()
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "releaseId": r["release_id"],
                "canCancel": bool(r["can_cancel"]),
                "expiresAt": r["expires"] * 1000,
                "status": "revoked"
                if r["revoked"]
                else "expired"
                if r["expires"] <= now
                else "inactive"
                if not r["current"]
                or not r["audience"]
                or r["status"] != "published"
                else "active",
            }
            for r in rows
        ]

    def revoke(self, actor: accounts.User, app_id: str, address: str) -> None:
        with self._transaction() as db:
            changed = db.execute(
                "UPDATE service_apps SET revoked=? "
                "WHERE id=? AND revoked IS NULL",
                (time.time(), app_id),
            )
            if not changed.rowcount:
                raise accounts.AccountError("找不到有效的應用。", 404)
            self.log.record_in(
                db,
                "service.revoke",
                actor=actor,
                target=app_id,
                address=address,
                detail=None,
            )

    def authenticate(self, header: str) -> ServiceUser | None:
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not re.fullmatch(
            r"ah_[A-Za-z0-9_-]{43}", token
        ):
            return None
        with closing(self._connect()) as db:
            row = db.execute(
                _LIVE + " AND a.token_hash=?", (time.time(), _digest(token))
            ).fetchone()
        return _identity(row) if row else None

    def active(self, app_id: str) -> bool:
        with closing(self._connect()) as db:
            return (
                db.execute(
                    _LIVE + " AND a.id=?", (time.time(), app_id)
                ).fetchone()
                is not None
            )

    def previous(self, user: ServiceUser, key: str, text: str) -> str | None:
        with closing(self._connect()) as db:
            row = db.execute(
                """SELECT payload_hash,session_id FROM service_runs
                WHERE app_id=? AND request_hash=?""",
                (user.id, _digest(key)),
            ).fetchone()
        if row is None:
            return None
        if row["payload_hash"] != _digest(text):
            raise accounts.AccountError(
                "此 Idempotency-Key 已用於其他內容。", 409
            )
        return row["session_id"]

    def record_run(
        self, user: ServiceUser, key: str, text: str, sid: str, address: str
    ) -> None:
        with self._transaction() as db:
            if not db.execute(
                _LIVE + " AND a.id=?", (time.time(), user.id)
            ).fetchone():
                raise accounts.AccountError("應用授權已失效。", 401)
            try:
                db.execute(
                    "INSERT INTO service_runs VALUES(?,?,?,?)",
                    (user.id, _digest(key), _digest(text), sid),
                )
            except sqlite3.IntegrityError as exc:
                raise accounts.AccountError(
                    "請求衝突，請使用原金鑰和內容重試。", 409
                ) from exc
            self.log.record_in(
                db,
                "service.run",
                actor=user,
                target=sid,
                address=address,
                detail={"agent": user.agent},
            )
