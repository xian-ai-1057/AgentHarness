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
    key_version INTEGER NOT NULL DEFAULT 1,
    release_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    can_cancel INTEGER NOT NULL,
    require_subject INTEGER NOT NULL DEFAULT 0,
    expires REAL NOT NULL,
    revoked REAL
);
-- 此表 app_id 是任務擁有者，隔離模式下含應用與使用者摘要。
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
    key_version: int


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _days(value: Any) -> int:
    if type(value) is not int or not 1 <= value <= 90:
        raise accounts.AccountError("有效期限為 1 到 90 天。")
    return value


def principal_id(owner: str) -> str:
    """授權、容量及模型清單以整個應用為單位，檔案與任務則使用完整 owner。"""
    return owner.partition(".")[0] if owner.startswith(PREFIX) else owner


def _token(require_subject: bool) -> str:
    # 舊版只接受 ah_ 後 43 字，不能把新模式的金鑰當成共用金鑰。
    return ("ah_user_" if require_subject else "ah_") + secrets.token_urlsafe(
        32
    )


def _identity(row: sqlite3.Row, subjects: tuple[str, ...]) -> ServiceUser:
    owner = row["id"]
    if row["require_subject"]:
        if len(subjects) != 1 or not re.fullmatch("[a-f0-9]{32}", subjects[0]):
            raise accounts.AccountError(
                "X-Harness-Subject 限一個 32 位小寫十六進位代號。"
            )
        owner += "." + _digest(owner + ":" + subjects[0])
    elif subjects:
        raise accounts.AccountError("這把金鑰未啟用使用者隔離。")
    return ServiceUser(
        id=owner,
        username="app:" + row["id"],
        display_name=row["name"],
        role="member",
        group_id=row["group_id"],
        agent=releases.PREFIX + row["release_id"],
        expires=row["expires"],
        can_cancel=bool(row["can_cancel"]),
        key_version=row["key_version"],
    )


class ServiceStore:
    def __init__(self, log: audit.AuditLog):
        self.log = log
        with closing(self._connect()) as db:
            db.executescript(_SCHEMA)
        with self._transaction() as db:
            columns = {
                r["name"] for r in db.execute("PRAGMA table_info(service_apps)")
            }
            for name, default in (("key_version", 1), ("require_subject", 0)):
                if name not in columns:
                    db.execute(
                        f"ALTER TABLE service_apps ADD COLUMN {name} "
                        f"INTEGER NOT NULL DEFAULT {default}"
                    )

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
        days = _days(body.get("days"))
        cancel = body.get("canCancel", False)
        scoped = body.get("requireSubject", False)
        if not isinstance(scoped, bool) or set(body) - {
            "name",
            "releaseId",
            "revision",
            "days",
            "canCancel",
            "requireSubject",
        }:
            raise accounts.AccountError("請確認應用欄位與使用者隔離設定。")
        if (
            not isinstance(name, str)
            or not 1 <= len(name.strip()) <= 64
            or not name.isprintable()
        ):
            raise accounts.AccountError("請填寫 1 到 64 個字的應用名稱。")
        if not isinstance(rid, str) or not isinstance(cancel, bool):
            raise accounts.AccountError("請指定發布版本及取消權限。")
        app_id = PREFIX + uuid.uuid4().hex
        token = _token(scoped)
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
                (id,name,token_hash,release_id,revision,can_cancel,expires,
                require_subject) VALUES(?,?,?,?,?,?,?,?)""",
                (
                    app_id,
                    name.strip(),
                    _digest(token),
                    rid,
                    row["revision"],
                    cancel,
                    expires,
                    scoped,
                ),
            )
            self.log.record_in(
                db,
                "service.issue",
                actor=actor,
                target=app_id,
                address=address,
                detail={
                    "release": rid,
                    "days": days,
                    "canCancel": cancel,
                    "requireSubject": scoped,
                },
            )
        return {
            "id": app_id,
            "token": token,
            "requireSubject": scoped,
            "expiresAt": expires * 1000,
            "keyVersion": 1,
        }

    def rotate(
        self,
        actor: accounts.User,
        app_id: str,
        body: dict[str, Any],
        address: str,
    ) -> dict[str, Any]:
        """更換同一應用唯一的有效金鑰，與撤銷、下架及其他換發共用寫鎖。"""
        version = body.get("keyVersion")
        if (
            type(version) is not int
            or version < 1
            or set(body) - {"keyVersion", "days"}
        ):
            raise accounts.AccountError(
                "請提供目前的金鑰版本，可另指定有效天數。"
            )
        days = _days(body["days"]) if "days" in body else None
        with self._transaction() as db:
            now = time.time()
            row = db.execute(_LIVE + " AND a.id=?", (now, app_id)).fetchone()
            if row is None or row["key_version"] != version:
                raise accounts.AccountError(
                    "應用已失效或金鑰已換發，請重新整理後再確認。", 409
                )
            scoped = bool(row["require_subject"])
            token = _token(scoped)
            expires = row["expires"] if days is None else now + days * 86400
            db.execute(
                "UPDATE service_apps SET token_hash=?, key_version=?, "
                "expires=? WHERE id=?",
                (_digest(token), version + 1, expires, app_id),
            )
            self.log.record_in(
                db,
                "service.rotate",
                actor=actor,
                target=app_id,
                address=address,
                detail={
                    "keyVersion": version + 1,
                    "days": days,
                    "expiresAt": expires * 1000,
                },
            )
        return {
            "id": app_id,
            "token": token,
            "requireSubject": scoped,
            "expiresAt": expires * 1000,
            "keyVersion": version + 1,
        }

    def catalog(
        self, limit: int | None = None, before: str | None = None, q: str = ""
    ) -> list[dict[str, Any]]:
        """舊版完整標籤包含失效應用。簽發選單只列仍有群組的已發布版本。"""
        if limit is None:
            clause = """WHERE r.id IN (
                SELECT id FROM agent_releases WHERE status='published'
                UNION SELECT release_id FROM service_apps
            )"""
            args = ()
        else:
            clause = """JOIN access_groups g ON g.id=r.group_id
                WHERE r.status='published'"""
            args = ()
            if before:
                clause += """ AND r.rowid < (SELECT rowid FROM agent_releases
                    WHERE id=?)"""
                args += (before,)
            if q:
                clause += """ AND (instr(lower(r.agent_name),lower(?))
                    OR instr(lower(r.author),lower(?))
                    OR instr(lower(g.name),lower(?)))"""
                args += (q, q, q)
        with closing(self._connect()) as db:
            rows = db.execute(
                f"""
                SELECT r.id,r.version,r.author,r.status,r.group_id,
                    r.revision,r.agent_name
                FROM agent_releases r {clause} ORDER BY r.rowid DESC LIMIT ?""",
                (*args, -1 if limit is None else limit),
            )
            return [
                {
                    "id": row["id"],
                    "version": row["version"],
                    "agent": {"name": row["agent_name"]},
                    "author": row["author"],
                    "status": row["status"],
                    "groupId": row["group_id"],
                    "publication": row["revision"],
                }
                for row in rows
            ]

    def list_apps(
        self, limit: int | None = None, before: str | None = None, q: str = ""
    ) -> list[dict[str, Any]]:
        clause = ""
        args = ()
        if before:
            clause += (
                " AND a.rowid < (SELECT rowid FROM service_apps WHERE id=?)"
            )
            args += (before,)
        if q:
            clause += (
                " AND (instr(lower(a.name),lower(?)) OR instr(a.id,lower(?)))"
            )
            args += (q, q)
        with closing(self._connect()) as db:
            rows = db.execute(
                f"""SELECT a.id,a.name,a.release_id,
                a.can_cancel,a.expires,a.key_version,a.require_subject,
                a.revoked, r.status,r.revision=a.revision AS current,
                r.author,r.agent_name,r.version,g.name AS audience
                FROM service_apps a
                LEFT JOIN agent_releases r ON r.id=a.release_id
                LEFT JOIN access_groups g ON g.id=r.group_id
                WHERE 1=1 {clause} ORDER BY a.rowid DESC LIMIT ?""",
                (*args, -1 if limit is None else limit),
            ).fetchall()
        now = time.time()
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "releaseId": r["release_id"],
                **(
                    {
                        "release": {
                            "name": r["agent_name"],
                            "version": r["version"],
                            "author": r["author"],
                            "group": r["audience"],
                        }
                    }
                    if limit is not None
                    else {}
                ),
                "canCancel": bool(r["can_cancel"]),
                "requireSubject": bool(r["require_subject"]),
                "keyVersion": r["key_version"],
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

    def authenticate(
        self, header: str, subjects: tuple[str, ...] = ()
    ) -> ServiceUser | None:
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not re.fullmatch(
            r"ah_(?:user_)?[A-Za-z0-9_-]{43}", token
        ):
            return None
        with closing(self._connect()) as db:
            row = db.execute(
                _LIVE + " AND a.token_hash=?", (time.time(), _digest(token))
            ).fetchone()
        if not row or bool(row["require_subject"]) != (
            len(token) == len("ah_user_") + 43
        ):
            return None
        return _identity(row, subjects)

    def active(self, app_id: str, key_version: int | None = None) -> bool:
        """已受理任務依應用授權繼續。HTTP 請求在等待後另核對原金鑰版本。"""
        with closing(self._connect()) as db:
            row = db.execute(
                _LIVE + " AND a.id=?", (time.time(), app_id)
            ).fetchone()
            return row is not None and (
                key_version is None or row["key_version"] == key_version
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
                _LIVE + " AND a.id=? AND a.key_version=?",
                (time.time(), principal_id(user.id), user.key_version),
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
                detail={"agent": user.agent, "keyVersion": user.key_version},
            )
