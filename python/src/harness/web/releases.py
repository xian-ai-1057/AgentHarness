"""團隊 Agent 的版本、審核與群組可見性。與帳號和稽核共用 SQLite 交易。"""

import dataclasses
import hashlib
import json
import sqlite3
import time
import uuid
from collections.abc import Callable
from contextlib import closing
from typing import Any

from harness import tools
from harness.web import accounts
from harness.web import audit
from harness.web import external_agents
from harness.web import groups
from harness.web.user_agents import UserAgent
from harness.web.user_agents import UserAgentError

PREFIX = "user:team-"
_SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_releases (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    author TEXT NOT NULL,
    version INTEGER NOT NULL,
    agent_name TEXT,
    snapshot TEXT NOT NULL,
    tool_manifest TEXT,
    submitted REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    group_id TEXT,
    reviewer TEXT,
    revision INTEGER NOT NULL,
    UNIQUE(agent_id, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_pending ON agent_releases(agent_id)
    WHERE status='pending';
CREATE UNIQUE INDEX IF NOT EXISTS one_published ON agent_releases(agent_id)
    WHERE status='published';
CREATE INDEX IF NOT EXISTS releases_owner ON agent_releases(owner_id);
CREATE INDEX IF NOT EXISTS releases_revision
    ON agent_releases(agent_id, revision);
CREATE INDEX IF NOT EXISTS releases_status ON agent_releases(status);
"""
# 群組移除後立即失效。即使是管理者，執行也要屬於發布對象。
_LIVE = """SELECT r.* FROM agent_releases r
    JOIN access_groups g ON g.id=r.group_id WHERE r.status='published'"""
_MEMBER = """ AND (g.id=? OR EXISTS (SELECT 1 FROM group_members m
    WHERE m.group_id=g.id AND m.user_id=?))"""
VIEWS = {
    "all": ("pending", "published", "rejected", "retired"),
    "pending": ("pending",),
    "published": ("published",),
    "history": ("rejected", "retired"),
}
_ACTIONS = {
    "approve": ("pending", "published"),
    "reject": ("pending", "rejected"),
    "retire": ("published", "retired"),
    "restore": ("retired", "published"),
}


def is_team(key: str | None) -> bool:
    return bool(key and key.startswith(PREFIX))


# 工具組與技能可能同名。每一種來源分開核准，不把端點或憑證存進版本庫。
Manifest = dict[str, dict[str, str]]


def fingerprint(item: tools.Tool, url: str | None = None) -> str:
    remote = item.func
    endpoint = None
    if isinstance(remote, external_agents.Remote):
        endpoint = remote.endpoint.model_dump(
            include={"url", "tool", "maxLevel", "resultLevel"}
        )
    contract = [
        item.to_schema(),
        item.needs_approval,
        item.force_approval,
        url,
        endpoint,
    ]
    return hashlib.sha256(
        json.dumps(contract, sort_keys=True).encode()
    ).hexdigest()


@dataclasses.dataclass(frozen=True)
class Snapshot(UserAgent):
    manifest: Manifest | None = None
    audience: str | None = None

    def allows(
        self, source: str, item: tools.Tool, url: str | None = None
    ) -> bool:
        digest = (self.manifest or {}).get(source, {}).get(item.name)
        return digest is not None and digest == fingerprint(item, url)

    def review(self, current: Manifest) -> list[dict[str, Any]] | None:
        if self.manifest is None:
            return None
        result = []
        for source, approved in self.manifest.items():
            live = current.get(source, {})
            result.append(
                {
                    "source": source,
                    "submitted": sorted(approved),
                    "missing": source not in current,
                    "added": sorted(live.keys() - approved.keys()),
                    "unavailable": sorted(
                        n for n, d in approved.items() if live.get(n) != d
                    ),
                }
            )
        return result


def _snapshot(row: sqlite3.Row) -> Snapshot:
    data = json.loads(row["snapshot"])
    for field in ("skills", "toolsets", "starters", "knowledge_bases"):
        data[field] = tuple(data[field])
    manifest = row["tool_manifest"]
    # 無工具組與技能的舊版沒有相應的工具可擴權。
    if manifest is None and not (data["toolsets"] or data["skills"]):
        manifest = "{}"
    return Snapshot(**data, manifest=json.loads(manifest) if manifest else None)


def _published(row: sqlite3.Row) -> UserAgent:
    item = _snapshot(row)
    return dataclasses.replace(
        item,
        id="team-" + row["id"],
        audience=row["group_id"],
        owner_id="",
        name=f"{item.name} · v{row['version']}",
    )


def _revision(db: sqlite3.Connection, agent_id: str) -> int:
    return db.execute(
        "SELECT coalesce(max(revision),0) FROM agent_releases WHERE agent_id=?",
        (agent_id,),
    ).fetchone()[0]


class ReleaseStore:
    def __init__(self, log: audit.AuditLog):
        self.log = log
        with closing(self._connect()) as db:
            db.executescript(_SCHEMA)
        with accounts._Transaction(self._connect()) as db:
            columns = {
                r["name"]
                for r in db.execute("PRAGMA table_info(agent_releases)")
            }
            if "agent_name" not in columns:
                db.execute(
                    "ALTER TABLE agent_releases ADD COLUMN agent_name TEXT"
                )
            # 名稱取自不可變的送審快照。舊程式回滾期間發布的版本也要補齊。
            db.create_function(
                "snapshot_name", 1, lambda raw: json.loads(raw)["name"]
            )
            db.execute("""UPDATE agent_releases
                SET agent_name=snapshot_name(snapshot)
                WHERE status IN ('published','retired')
                AND agent_name IS NULL""")
            # 先補齊舊庫的 agent_name，讓成員翻頁時可從索引篩選群組與名稱。
            # 舊索引有相同前綴，若保留，SQLite 可能仍回表讀取大量快照。
            db.execute("""CREATE INDEX IF NOT EXISTS releases_directory
                ON agent_releases(status, submitted DESC, group_id, agent_name)
                """)
            db.execute("DROP INDEX IF EXISTS releases_menu")
            if "tool_manifest" not in columns:
                db.execute(
                    "ALTER TABLE agent_releases ADD COLUMN tool_manifest TEXT"
                )

    def _connect(self):
        db = sqlite3.connect(self.log.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        return db

    def visible(
        self,
        user_id: str,
        *,
        limit: int | None = None,
        before: str | None = None,
        q: str = "",
        name: str | None = None,
    ) -> list[UserAgent]:
        """先依發布狀態與成員資格篩選，再取頁面或指定版本。"""
        query = _LIVE + _MEMBER
        args = [groups.EVERYONE_ID, user_id]
        if name is not None:
            query += " AND r.id=?"
            args.append(name[len(PREFIX) :])
        if q:
            query += " AND instr(lower(r.agent_name),lower(?))"
            args.append(q)
        if before is not None:
            # 游標只用來定位。已下架仍可續查，不可用來取得該版內容。
            query += """ AND (r.submitted,r.rowid) < (
                SELECT submitted,rowid FROM agent_releases WHERE id=?
            )"""
            args.append(before)
        query += " ORDER BY r.submitted DESC,r.rowid DESC LIMIT ?"
        with closing(self._connect()) as db:
            return [
                _published(row)
                for row in db.execute(
                    query, (*args, limit if limit is not None else -1)
                )
            ]

    def active(self, key: str, user_id: str | None = None) -> UserAgent | None:
        query = _LIVE + " AND r.id=?"
        args = [key[len(PREFIX) :]]
        if user_id is not None:
            query += _MEMBER
            args.extend([groups.EVERYONE_ID, user_id])
        with closing(self._connect()) as db:
            row = db.execute(query, args).fetchone()
            return _published(row) if row else None

    def statuses(self, owner_id: str) -> dict[str, list[dict[str, Any]]]:
        """選單只取最新與發布中版本，避免每次重新讀取所有歷史指示。"""
        result: dict[str, list[dict[str, Any]]] = {}
        with closing(self._connect()) as db:
            for aid, version, status in db.execute(
                """SELECT agent_id, version, status FROM agent_releases r
                WHERE owner_id=? AND (status='published' OR version=(
                    SELECT MAX(version) FROM agent_releases
                    WHERE agent_id=r.agent_id))
                ORDER BY version DESC""",
                (owner_id,),
            ):
                result.setdefault(aid, []).append(
                    {"version": version, "status": status}
                )
        return result

    def history(
        self,
        current: Manifest,
        view: str = "all",
        before: str | None = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        # 先用小欄位選出本頁，再讀完整快照。跨頁仍依同一草稿的所有版本
        # 取得最新 revision 與發布中的版本，避免過期畫面覆蓋新版。
        states = VIEWS[view]
        placeholders = ",".join("?" for _ in states)
        cursor = ""
        args: list[Any] = list(states)
        if before is not None:
            cursor = "AND rowid < (SELECT rowid FROM agent_releases WHERE id=?)"
            args.append(before)
        args.append(limit)
        query = f"""SELECT r.*,
            (SELECT max(revision) FROM agent_releases
             WHERE agent_id=r.agent_id) AS current,
            (SELECT version FROM agent_releases
             WHERE agent_id=r.agent_id AND status='published') AS active
            FROM agent_releases r WHERE r.rowid IN (
                SELECT rowid FROM agent_releases
                WHERE status IN ({placeholders}) {cursor}
                ORDER BY rowid DESC LIMIT ?
            ) ORDER BY r.rowid DESC"""
        with closing(self._connect()) as db:
            results = []
            for row in db.execute(query, args):
                item = _snapshot(row)
                results.append(
                    {
                        "id": row["id"],
                        "agentId": row["agent_id"],
                        "author": row["author"],
                        "version": row["version"],
                        "status": row["status"],
                        "revision": row["current"],
                        "publication": row["revision"],
                        "activeVersion": row["active"],
                        "groupId": row["group_id"],
                        "submittedAt": row["submitted"] * 1000,
                        "reviewer": row["reviewer"],
                        "agent": item.info(),
                        "toolReview": item.review(current),
                        "ownerId": row["owner_id"],
                    }
                )
            return results

    def submit(
        self,
        user: accounts.User,
        item: UserAgent,
        address: str,
        manifest: Manifest,
    ) -> None:
        with accounts._Transaction(self._connect()) as db:
            if db.execute(
                "SELECT 1 FROM agent_releases "
                "WHERE agent_id=? AND status='pending'",
                (item.id,),
            ).fetchone():
                raise UserAgentError("已有待審版本。", 409)
            version = db.execute(
                "SELECT coalesce(max(version),0)+1 FROM agent_releases "
                "WHERE agent_id=?",
                (item.id,),
            ).fetchone()[0]
            rid = uuid.uuid4().hex
            db.execute(
                """INSERT INTO agent_releases
                (id,agent_id,owner_id,author,version,snapshot,submitted,revision,tool_manifest)
                VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    rid,
                    item.id,
                    user.id,
                    user.username,
                    version,
                    json.dumps(dataclasses.asdict(item)),
                    time.time(),
                    _revision(db, item.id) + 1,
                    json.dumps(manifest),
                ),
            )
            self.log.record_in(
                db,
                "agent.submit",
                actor=user,
                address=address,
                target=item.name,
                detail={"release": rid, "version": version, "agentId": item.id},
            )

    def decide(
        self,
        user: accounts.User,
        rid: str,
        body: dict[str, Any],
        address: str,
        validate: Callable[[Snapshot], None],
    ) -> str | None:
        """同一草稿的所有版本共用 revision，以免舊畫面覆蓋別人剛發布的版本。"""
        action = body.get("action")
        if not isinstance(action, str) or action not in _ACTIONS:
            raise UserAgentError("無效的操作")
        before, after = _ACTIONS[action]
        # 資源檢查會開其他連線。先查不可變的送審內容，取得寫鎖後再比對狀態。
        if after == "published":
            with closing(self._connect()) as db:
                frozen = db.execute(
                    "SELECT * FROM agent_releases WHERE id=?", (rid,)
                ).fetchone()
            if not frozen:
                raise UserAgentError("找不到版本", 404)
            if frozen["status"] != before:
                raise UserAgentError("版本狀態已變更，請重新整理。", 409)
            if frozen["owner_id"] == user.id:
                raise UserAgentError("請由另一位管理者審核或復原。", 403)
            validate(_snapshot(frozen))
        with accounts._Transaction(self._connect()) as db:
            row = db.execute(
                "SELECT * FROM agent_releases WHERE id=?", (rid,)
            ).fetchone()
            if not row:
                raise UserAgentError("找不到版本", 404)
            if user.id == row["owner_id"] and action != "retire":
                raise UserAgentError("請由另一位管理者審核或復原。", 403)
            aid = row["agent_id"]
            revision = _revision(db, aid)
            if (
                row["status"] != before
                or type(body.get("revision")) is not int
                or body["revision"] != revision
            ):
                raise UserAgentError("版本狀態已變更，請重新整理。", 409)
            item = _snapshot(row)
            group_id = row["group_id"]
            withdrawn = rid if action == "retire" else None
            if after == "published":
                if action == "approve":
                    group_id = body.get("groupId")
                if (
                    not isinstance(group_id, str)
                    or not db.execute(
                        "SELECT 1 FROM access_groups WHERE id=?", (group_id,)
                    ).fetchone()
                ):
                    raise UserAgentError("請選擇有效的發布群組。")
                current = db.execute(
                    "SELECT id FROM agent_releases "
                    "WHERE agent_id=? AND status='published'",
                    (aid,),
                ).fetchone()
                if current:
                    withdrawn = current[0]
                    db.execute(
                        "UPDATE agent_releases SET status='retired' WHERE id=?",
                        (withdrawn,),
                    )
            db.execute(
                """UPDATE agent_releases SET status=?, group_id=?, revision=?,
                reviewer=coalesce(reviewer,?), agent_name=? WHERE id=?""",
                (after, group_id, revision + 1, user.username, item.name, rid),
            )
            self.log.record_in(
                db,
                "agent." + action,
                actor=user,
                address=address,
                target=item.name,
                detail={
                    "release": rid,
                    "version": row["version"],
                    "agentId": aid,
                    "groupId": group_id,
                    "withdrawn": withdrawn,
                },
            )
            return PREFIX + withdrawn if withdrawn else None
