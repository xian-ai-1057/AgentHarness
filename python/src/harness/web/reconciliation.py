"""離線比對應用任務與對話檔。不載入專案、模型或工具，不輸出內容。"""

import json
import pathlib
import re
import sqlite3
from collections import Counter
from collections.abc import Iterator
from contextlib import closing

from harness import delegation
from harness.web import accounts
from harness.web import datastore
from harness.web import services


def _review(path: pathlib.Path) -> list[str]:
    """只用訊息的角色與識別碼配對，不從工具回應推論外部操作已成功。"""
    meta = path.with_suffix(".meta.json")
    if path.resolve() != path or meta.resolve() != meta:
        return ["invalidPath"]
    if not path.is_file():
        return ["missingLog"]
    reasons = set()
    pending = Counter()
    last = None
    try:
        with path.open(encoding="utf-8") as log:
            for line in log:
                msg = json.loads(line)
                role = msg["role"]
                if role != "harness":
                    last = msg
                if role == "assistant":
                    for call in msg.get("tool_calls") or []:
                        pending[call["id"]] += 1
                elif role == "tool":
                    if str(msg.get("content")).startswith(
                        delegation.ERROR_PREFIX
                    ):
                        reasons.add("toolError")
                    key = msg["tool_call_id"]
                    if not pending[key]:
                        reasons.add("unexpectedResult")
                    else:
                        pending[key] -= 1
        if any(pending.values()):
            reasons.add("missingResult")
        if not meta.is_file():
            return sorted(reasons | {"missingMetadata"})
        state = json.loads(meta.read_text(encoding="utf-8"))
        if (
            state.get("running")
            or state.get("serviceStatus") != "done"
            or state.get("serviceStop") != "end_turn"
            or not last
            or last["role"] != "assistant"
            or not isinstance(last.get("content"), str)
        ):
            reasons.add("unfinished")
    except (ValueError, TypeError, KeyError, AttributeError, OSError):
        reasons.add("unreadable")
    return sorted(reasons)


def findings(root: pathlib.Path) -> Iterator[dict]:
    """串流列出需對帳的識別碼。未寫入本機的任務需另查呼叫端。"""
    root = root.resolve()
    db_path = root / accounts.DB_FILE
    datastore._check_database(db_path)
    users = root / accounts.USERS_DIR
    if users.resolve() != users:
        raise datastore.DataError("使用者資料路徑異常。")
    with closing(
        sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True)
    ) as db:
        has_runs = db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='service_runs'"
        ).fetchone()
        if has_runs:
            for app, sid in db.execute(
                "SELECT app_id,session_id FROM service_runs"
            ):
                _validate_ids(app, sid)
                log = users / app / "sessions" / f"{sid}.jsonl"
                if reasons := _review(log):
                    yield {
                        "appId": services.principal_id(app),
                        "runId": sid,
                        "reasons": reasons,
                    }
        # 資料庫快照不包含 JSONL。回到舊快照後仍可能留有較新的對話。
        if not users.exists():
            return
        for folder in users.iterdir():
            if not folder.name.startswith(services.PREFIX):
                continue
            directory = folder / "sessions"
            if directory.resolve() != directory:
                raise datastore.DataError("應用資料路徑異常。")
            if not directory.exists():
                continue
            for path in directory.iterdir():
                if not path.name.endswith((".jsonl", ".meta.json")):
                    continue
                app, sid = folder.name, path.name.split(".")[0]
                _validate_ids(app, sid)
                if (
                    path.suffix == ".json"
                    and (directory / f"{sid}.jsonl").is_file()
                ):
                    continue
                if (
                    not has_runs
                    or not db.execute(
                        "SELECT 1 FROM service_runs "
                        "WHERE app_id=? AND session_id=?",
                        (app, sid),
                    ).fetchone()
                ):
                    yield {
                        "appId": services.principal_id(app),
                        "runId": sid,
                        "reasons": ["missingLedger"],
                    }


def _validate_ids(app: str, sid: str) -> None:
    if not (
        isinstance(app, str)
        and re.fullmatch(
            services.PREFIX + r"[a-f0-9]{32}(?:[.][a-f0-9]{64})?", app
        )
        and isinstance(sid, str)
        and re.fullmatch("[a-f0-9]{32}", sid)
    ):
        raise datastore.DataError("應用或任務識別碼格式異常。")
