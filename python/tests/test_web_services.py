"""應用金鑰、版本、權限與任務生命週期。"""

import asyncio
import json
import shutil
import sqlite3

import aiohttp
import pytest
from aiohttp.test_utils import TestClient
from aiohttp.test_utils import TestServer

from harness import cli
from harness import project
from harness.web import accounts
from harness.web import audit
from harness.web import datastore
from harness.web import server
from tests import conftest
from tests import test_web_accounts
from tests.test_web_releases import actors
from tests.test_web_releases import decide
from tests.test_web_releases import queue
from tests.test_web_releases import submit
from tests.test_web_user_agents import LAWYER
from tests.test_web_user_agents import tool_names

site = test_web_accounts.site
fast_hash = test_web_accounts.fast_hash


async def setup(s, group=False):
    boss, alice, _ = await actors(s)
    audience = "everyone"
    if group:
        _, data = await boss.api(
            "POST", "/admin/groups", {"name": "受限的群組", "toolsets": []}
        )
        audience = data["id"]
    _, draft = await alice.api("POST", "/agents", LAWYER)
    assert await submit(alice, draft) == 201
    [item] = await queue(boss)
    assert await decide(boss, item, "approve", audience) == 200
    [published] = await queue(boss)
    return (
        boss,
        alice,
        {
            "releaseId": item["id"],
            "revision": published["publication"],
            "name": "試用",
            "days": 7,
        },
    )


async def issue(boss, body, **changes):
    status, app = await boss.api("POST", "/admin/apps", {**body, **changes})
    assert status == 201
    return app


async def call(
    client,
    app,
    sid=None,
    *,
    method=None,
    key="unique",
    text="私密問題",
    extra=None,
):
    headers = {"Authorization": "Bearer " + app["token"]}
    if key:
        headers["Idempotency-Key"] = key
    return await client.request(
        method or ("GET" if sid else "POST"),
        "/api/v1/runs" + ("/" + sid if sid else ""),
        headers=headers,
        json=None if sid else {"text": text, **(extra or {})},
    )


async def finish(client, app, sid):
    async with asyncio.timeout(4):
        while True:
            response = await call(client, app, sid)
            assert response.status == 200
            data = await response.json()
            if data["status"] != "running":
                return data
            await asyncio.sleep(0.01)


async def test_credentials_and_contract(site):
    s = await site()
    boss, alice, body = await setup(s)
    assert (await alice.api("POST", "/admin/apps", body))[0] == 403
    assert (await alice.api("GET", "/admin/apps"))[0] == 403
    for changes in [
        {"days": 0},
        {"days": 91},
        {"days": True},
        {"canCancel": "yes"},
        {"name": "  "},
    ]:
        assert (await boss.api("POST", "/admin/apps", {**body, **changes}))[
            0
        ] == 400
    assert (await boss.api("POST", "/admin/apps", {**body, "revision": -1}))[
        0
    ] == 409
    app = await issue(boss, body)
    _, apps = await boss.api("GET", "/admin/apps")
    assert "token" not in apps["apps"][0]
    assert apps["apps"][0]["status"] == "active"
    assert (await boss.api("POST", "/v1/runs", {"text": "問"}))[0] == 401
    headers = {"Authorization": "Bearer " + app["token"]}
    for path in ["/api/project", "/api/admin/apps", "/api/sessions"]:
        assert (await s.client.get(path, headers=headers)).status == 401
    assert (
        await s.client.post(
            "/api/v1/runs", json={}, headers={**headers, **boss.headers}
        )
    ).status == 401
    assert (await call(s.client, {"token": "invalid"})).status == 401
    for key in ("", "x" * 129, "key space"):
        assert (await call(s.client, app, key=key)).status == 400
    for field in ("agent", "model", "folder", "options", "sessionId"):
        assert (await call(s.client, app, extra={field: "main"})).status == 400
    assert not s.model.requests
    assert app["token"].encode() not in (s.root / accounts.DB_FILE).read_bytes()


async def test_dedup_concurrent_requests_replay_restart_and_isolation(site):
    s = await site(
        [conftest.text_response("答案甲"), conftest.text_response("答案乙")]
    )
    boss, alice, body = await setup(s, group=True)
    a = await issue(boss, body)
    b = await issue(boss, body, name="乙", canCancel=True)
    rs = await asyncio.gather(*(call(s.client, a) for _ in range(12)))
    assert [r.status for r in rs].count(202) == 1
    assert [r.status for r in rs].count(200) == 11
    ids = {(await r.json())["id"] for r in rs}
    assert len(ids) == 1
    sid = ids.pop()
    assert all(r.headers["Location"] == "/api/v1/runs/" + sid for r in rs)
    done = await finish(s.client, a, sid)
    assert done == {"status": "done", "id": sid, "output": "答案甲"}
    assert (await call(s.client, a, text="其他內容")).status == 409
    assert (await call(s.client, b, sid)).status == 404
    assert (await call(s.client, b, sid, method="DELETE")).status == 404
    assert (await call(s.client, a, sid, method="DELETE")).status == 403
    assert (await alice.api("GET", "/sessions/" + sid))[0] == 404
    assert (await boss.api("GET", "/sessions/" + sid))[0] == 404
    opened = await (await call(s.client, b)).json()
    assert opened["id"] != sid
    assert (await finish(s.client, b, opened["id"]))["output"] == "答案乙"
    assert len(s.model.requests) == 2
    for req, app in zip(s.model.requests, [a, b], strict=True):
        assert req["caller"].user == "app:" + app["id"]
        assert "read_file" not in tool_names(req)
        assert LAWYER["instructions"] in req["messages"][0]["content"]
    _, log = await boss.api("GET", "/admin/audit?category=service")
    assert [x["action"] for x in log["entries"]].count("service.run") == 2
    assert all(
        value not in str(log)
        for value in ("私密問題", "答案甲", "unique", a["token"])
    )
    await s.client.close()
    with project.load_project(s.root) as loaded:
        new = server.create_app(loaded, model_fn=s.model)
        async with TestClient(
            TestServer(new), cookie_jar=aiohttp.DummyCookieJar()
        ) as client:
            duplicate = await call(client, a)
            assert duplicate.status == 200
            assert await duplicate.json() == done
            assert len(s.model.requests) == 2


async def test_release_retire_restore_expiry_and_revoke(site):
    s = await site()
    boss, alice, body = await setup(s)
    a = await issue(boss, body)
    b = await issue(boss, body)
    path = "/admin/apps/" + a["id"]
    assert (await alice.api("DELETE", path))[0] == 403
    assert (await boss.api("DELETE", path))[0] == 200
    assert (await call(s.client, a)).status == 401
    [item] = await queue(boss)
    assert await decide(boss, item, "retire") == 200
    assert (await call(s.client, b)).status == 401
    assert await decide(boss, (await queue(boss))[0], "restore") == 200
    assert (await call(s.client, b)).status == 401
    assert (await boss.api("POST", "/admin/apps", body))[0] == 409
    c = await issue(boss, body, revision=(await queue(boss))[0]["publication"])
    with sqlite3.connect(s.root / accounts.DB_FILE) as db:
        db.execute("UPDATE service_apps SET expires=1 WHERE id=?", (c["id"],))
    assert (await call(s.client, c)).status == 401
    _, listing = await boss.api("GET", "/admin/apps")
    assert [x["status"] for x in listing["apps"]] == [
        "expired",
        "inactive",
        "revoked",
    ]


@pytest.mark.parametrize("operation", ["cancel", "revoke", "retire"])
async def test_stop_and_release_capacity(site, monkeypatch, operation):
    monkeypatch.setenv("HARNESS_MAX_RUNS_PER_USER", "1")
    s = await site()
    boss, _, body = await setup(s)
    a = await issue(boss, body, canCancel=True)
    b = await issue(boss, body, canCancel=True)
    running = asyncio.Event()
    stopped = asyncio.Event()

    async def slow(*_):
        try:
            running.set()
            await asyncio.Event().wait()
            yield "never"
        finally:
            stopped.set()

    ws = s.client.server.app[server._WORKSPACE]
    monkeypatch.setattr(ws, "_model_fn", slow)
    first = await call(s.client, a)
    sid = (await first.json())["id"]
    await asyncio.wait_for(running.wait(), 2)
    assert (await call(s.client, a)).status == 200
    overloaded = await call(s.client, a, key="second")
    assert overloaded.status == 429 and overloaded.headers["Retry-After"] == "1"
    assert (await call(s.client, b, sid, method="DELETE")).status == 404
    assert not stopped.is_set()
    if operation == "cancel":
        assert (await call(s.client, a, sid, method="DELETE")).status == 202
        assert (await finish(s.client, a, sid))["status"] == "stopped"
    elif operation == "revoke":
        assert (await boss.api("DELETE", "/admin/apps/" + a["id"]))[0] == 200
    else:
        assert await decide(boss, (await queue(boss))[0], "retire") == 200
    await asyncio.wait_for(stopped.wait(), 2)
    async with asyncio.timeout(2):
        while (await boss.api("GET", "/admin/capacity"))[1]["active"]:
            await asyncio.sleep(0.01)
    if operation != "cancel":
        assert (await call(s.client, a, sid)).status == 401


async def test_no_unattended_approval_or_error_leak(site):
    s = await site(
        [
            conftest.tool_response(test_web_accounts.WRITE),
            conftest.text_response("拒絕"),
            RuntimeError("敏感內部錯誤"),
        ]
    )
    boss, _, body = await setup(s)
    app = await issue(boss, body)
    first = await (await call(s.client, app)).json()
    assert (await finish(s.client, app, first["id"]))["output"] == "拒絕"
    assert not (test_web_accounts.private(s.root, app["id"]) / "a.md").exists()
    next_run = await (await call(s.client, app, key="other")).json()
    assert await finish(s.client, app, next_run["id"]) == {
        "id": next_run["id"],
        "status": "error",
    }


async def test_usage_record_after_final_answer(site):
    s = await site([conftest.text_response("783")])
    boss, _, body = await setup(s)
    app = await issue(boss, body)
    first = await (await call(s.client, app)).json()
    sid = first["id"]
    ws = s.client.server.app[server._WORKSPACE]
    assert (await finish(s.client, app, sid))["status"] == "done"
    assert sid not in ws._states
    path = next(s.root.rglob(sid + ".jsonl"))
    with path.open("a", encoding="utf8") as f:
        f.write(
            json.dumps(
                {
                    "role": "harness",
                    "type": "usage",
                    "tokens": 272,
                    "estimate": 330,
                }
            )
            + "\n"
        )
    assert await finish(s.client, app, sid) == {
        "id": sid,
        "status": "done",
        "output": "783",
    }
    assert sid not in ws._states


async def test_audit_write_fails_before_dispatch(site, monkeypatch):
    s = await site([conftest.text_response("允許")])
    boss, _, body = await setup(s)
    app = await issue(boss, body)
    log = s.client.server.app[server._AUDIT]

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("no space")

    with monkeypatch.context() as m:
        m.setattr(log, "record_in", fail)
        response = await call(s.client, app)
        assert response.status == 503 and response.headers["Retry-After"] == "1"
    assert not s.model.requests
    retried = await call(s.client, app)
    assert retried.status == 202
    assert (await finish(s.client, app, (await retried.json())["id"]))[
        "output"
    ] == "允許"
    assert len(s.model.requests) == 1


async def test_app_limits_independent_of_humans(site, monkeypatch):
    monkeypatch.setenv("HARNESS_MAX_RUNS", "3")
    monkeypatch.setenv("HARNESS_MAX_RUNS_PER_APP", "2")
    monkeypatch.setenv("HARNESS_MAX_RUNS_PER_USER", "1")
    s = await site()
    boss, _, body = await setup(s)
    a = await issue(boss, body)
    b = await issue(boss, body)

    async def slow(*_):
        await asyncio.Event().wait()
        yield "never"

    ws = s.client.server.app[server._WORKSPACE]
    monkeypatch.setattr(ws, "_model_fn", slow)
    for key in ("one", "two"):
        assert (await call(s.client, a, key=key)).status == 202
    assert (await call(s.client, a, key="three")).status == 429
    assert (await call(s.client, b)).status == 202
    full = await call(s.client, b, key="other")
    assert full.status == 503 and full.headers["Retry-After"] == "1"
    _, data = await boss.api("GET", "/admin/capacity")
    assert data["active"] == 3 and data["rejectedPerApp"] == 1
    assert data["rejectedPerUser"] == 0 and data["rejectedGlobal"] == 1


async def test_restart_does_not_reexecute_interrupted_task(site, monkeypatch):
    s = await site()
    boss, _, body = await setup(s)
    app = await issue(boss, body)
    started = asyncio.Event()

    async def slow(*_):
        started.set()
        await asyncio.Event().wait()
        yield "never"

    ws = s.client.server.app[server._WORKSPACE]
    monkeypatch.setattr(ws, "_model_fn", slow)
    first = await (await call(s.client, app)).json()
    await asyncio.wait_for(started.wait(), 2)
    await s.client.close()
    with project.load_project(s.root) as loaded:
        new = server.create_app(loaded, model_fn=s.model)
        async with TestClient(
            TestServer(new), cookie_jar=aiohttp.DummyCookieJar()
        ) as client:
            result = await call(client, app)
            assert result.status == 200
            assert await result.json() == {
                "id": first["id"],
                "status": "interrupted",
            }
            assert not s.model.requests


async def test_group_deletion_and_incomplete_answer(site):
    s = await site(
        [conftest.text_response("中斷的內容", finish_reason="length")]
    )
    boss, _, body = await setup(s, group=True)
    app = await issue(boss, body)
    opened = await (await call(s.client, app)).json()
    assert await finish(s.client, app, opened["id"]) == {
        "id": opened["id"],
        "status": "incomplete",
    }
    [published] = await queue(boss)
    assert (await boss.api("DELETE", "/admin/groups/" + published["groupId"]))[
        0
    ] == 200
    assert (await call(s.client, app, opened["id"])).status == 401
    assert (await call(s.client, app, key="after-deletion")).status == 401


async def test_service_input_floor_before_first_dispatch(site):
    s = await site(
        extra="""
dataClassification:
  inputLevel: confidential
  defaultClearance: internal
  models:
    local-gemma: confidential
  routeTo: local-gemma
""",
        script=[conftest.text_response("受限回覆")],
    )
    boss, _, body = await setup(s)
    app = await issue(boss, body)
    sid = (await (await call(s.client, app)).json())["id"]
    assert (await finish(s.client, app, sid))["output"] == "受限回覆"
    assert [r["model"] for r in s.model.requests] == ["local-gemma"]


@pytest.mark.parametrize("mode", ["snapshot", "volume"])
async def test_recovery_invalidates_old_sessions_and_prevents_replay(
    site, mode, tmp_path, capsys
):
    # 備份之後完成一次工具呼叫，再撤銷金鑰。恢復舊資料不應讓它復活。

    read = ("read_file", {"path": "report.md"})
    s = await site(
        [conftest.tool_response(read), conftest.text_response("完成")] * 2
    )
    boss, _, body = await setup(s)
    app = await issue(boss, body)
    await s.client.close()
    path = test_web_accounts.private(s.root, app["id"])
    path.mkdir(parents=True, exist_ok=True)
    (path / "report.md").write_text("已讀取測試文件", encoding="utf8")
    if mode == "snapshot":
        snapshot = datastore.create_snapshot(s.root)
    else:
        shutil.copytree(s.root, tmp_path / "copy")

    with project.load_project(s.root) as loaded:
        async with TestClient(
            TestServer(server.create_app(loaded, model_fn=s.model)),
            cookie_jar=aiohttp.DummyCookieJar(),
        ) as client:
            first = await (await call(client, app)).json()
            assert (await finish(client, app, first["id"]))["status"] == "done"
            result = s.model.requests[1]["messages"][-1]
            assert (
                result["role"] == "tool"
                and "已讀取測試文件" in result["content"]
            )
            assert (
                await client.delete(
                    "/api/admin/apps/" + app["id"], headers=boss.headers
                )
            ).status == 200
            assert (await call(client, app)).status == 401

    if mode == "snapshot":
        root = s.root
        datastore.restore(root, snapshot.name)
    else:
        root = tmp_path / "copy"
        datastore.invalidate_restored_access(root)
    capsys.readouterr()
    status = cli.main(["data", "reconcile", "-p", str(root)])
    report = capsys.readouterr().out
    if mode == "snapshot":
        assert status == 2
        assert json.loads(report) == {
            "appId": app["id"],
            "runId": first["id"],
            "reasons": ["missingLedger"],
        }
    else:
        # 完整副本不含備份點之後的檔案，這段缺口只能靠外部紀錄。
        assert status == 0 and not report
    with project.load_project(root) as loaded:
        async with TestClient(
            TestServer(server.create_app(loaded, model_fn=s.model)),
            cookie_jar=aiohttp.DummyCookieJar(),
        ) as client:
            replay = await call(client, app)
            assert (replay.status, len(s.model.requests)) == (401, 2)
            assert (
                await client.get("/api/admin/apps", headers=boss.headers)
            ).status == 401
            fresh = await test_web_accounts.Site(client, root, s.model).login(
                "boss", "boss-password-1"
            )
            status, apps = await fresh.api("GET", "/admin/apps")
            assert status == 200 and apps["apps"][0]["status"] == "revoked"
            log = audit.AuditLog.for_project(root)
            [entry] = [
                e for e in log.query() if e.action == "settings.recovery"
            ]
            assert (
                entry.detail["revokedApps"] == 1
                and entry.detail["endedSessions"] >= 1
            )
            assert log.verify()["ok"]
            assert app["token"] not in str(entry)


async def test_reconcile_reports_gaps_without_data_or_side_effects(
    site, capsys
):
    s = await site([conftest.text_response("敏感答案")])
    boss, _, body = await setup(s)
    app = await issue(boss, body)
    sid = (await (await call(s.client, app)).json())["id"]
    assert (await finish(s.client, app, sid))["status"] == "done"
    await s.client.close()
    log = next(s.root.rglob(sid + ".jsonl"))
    cmd = ["data", "reconcile", "-p", str(s.root)]
    capsys.readouterr()
    assert cli.main(cmd) == 0
    assert not capsys.readouterr().out
    planned = conftest.tool_response(
        ("read_file", {"path": "敏感參數"})
    ).message
    result = {
        "role": "tool",
        "tool_call_id": planned["tool_calls"][0]["id"],
        "content": "敏感輸出",
    }

    def check(*reasons):
        assert cli.main(cmd) == 2
        output = capsys.readouterr().out
        assert json.loads(output) == {
            "appId": app["id"],
            "runId": sid,
            "reasons": list(reasons),
        }
        assert "敏感" not in output and app["token"] not in output

    # 同一個 tool_call_id 在下一輪又出現，舊回應不能算在新呼叫上。
    with log.open("a", encoding="utf8") as f:
        for msg in (
            planned,
            result,
            planned,
            {"role": "assistant", "content": "回覆"},
        ):
            print(json.dumps(msg), file=f)
    check("missingResult")
    result["content"] = "[錯誤] 暫時無法確定操作結果"
    with log.open("a", encoding="utf8") as f:
        for msg in (result, {"role": "assistant", "content": "回覆"}):
            print(json.dumps(msg), file=f)
    check("toolError")
    with log.open("a") as f:
        f.write("{")
    check("toolError", "unreadable")
    log.unlink()
    check("missingLog")
    assert len(s.model.requests) == 1


async def test_interruption_after_read_before_result(site, monkeypatch, capsys):
    from harness import tools

    read = ("read_file", {"path": "once.md"})
    s = await site([conftest.tool_response(read)])
    boss, _, body = await setup(s)
    app = await issue(boss, body)
    path = test_web_accounts.private(s.root, app["id"])
    path.mkdir(parents=True, exist_ok=True)
    (path / "once.md").write_text("已執行", encoding="utf8")
    invoked = asyncio.Event()
    original = tools.invoke
    calls = []

    async def withhold(*args):
        result = await original(*args)
        assert "已執行" in result
        calls.append(result)
        invoked.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(tools, "invoke", withhold)
    response = await call(s.client, app)
    sid = (await response.json())["id"]
    await asyncio.wait_for(invoked.wait(), 3)
    await s.client.close()
    capsys.readouterr()
    assert cli.main(["data", "reconcile", "-p", str(s.root)]) == 2
    row = json.loads(capsys.readouterr().out)
    assert row["runId"] == sid and "missingResult" in row["reasons"]
    with project.load_project(s.root) as loaded:
        async with TestClient(
            TestServer(server.create_app(loaded, model_fn=s.model)),
            cookie_jar=aiohttp.DummyCookieJar(),
        ) as client:
            replay = await call(client, app)
            assert replay.status == 200
            assert await replay.json() == {"id": sid, "status": "interrupted"}
    assert len(calls) == len(s.model.requests) == 1


async def test_release_tool_changes_do_not_reach_web_or_app(site):
    import dataclasses

    s = await site([conftest.text_response("ok") for _ in range(3)])
    boss, alice, body = await setup(s)
    app = await issue(boss, body)
    ws = s.client.server.app[server._WORKSPACE]
    files = ws.project.toolsets["files"]
    read = next(t for t in files if t.name == "read_file")
    ws.project.toolsets["files"] = [
        dataclasses.replace(t, needs_approval=not t.needs_approval)
        if t.name == "write_file"
        else t
        for t in files
    ] + [dataclasses.replace(read, name="new_tool")]
    response = await call(s.client, app)
    assert response.status == 202
    assert (await finish(s.client, app, (await response.json())["id"]))[
        "status"
    ] == "done"
    _, project_info = await alice.api("GET", "/project")
    team = next(a for a in project_info["agents"] if a.get("team"))
    draft = next(a for a in project_info["agents"] if a.get("custom"))
    for agent in (team, draft):
        status, chat = await alice.api(
            "POST", "/sessions", {"agent": agent["name"], "text": "問"}
        )
        assert status == 201
        await alice.wait_idle(chat["id"])
    for names in [tool_names(r) for r in s.model.requests[:2]] + [
        team["tools"]
    ]:
        assert "read_file" in names
        assert "new_tool" not in names and "write_file" not in names
    assert {"new_tool", "write_file"} <= set(tool_names(s.model.requests[2]))


async def test_app_catalog_only_shows_publishable_and_linked_labels(site):
    s = await site()
    boss, alice, body = await setup(s)
    await issue(boss, body)
    [published] = await queue(boss)
    assert await decide(boss, published, "retire") == 200
    for name, action in [("不相關", "reject"), ("新版本", "approve")]:
        _, draft = await alice.api("POST", "/agents", {**LAWYER, "name": name})
        assert await submit(alice, draft) == 201
        assert (
            await decide(boss, (await queue(boss))[0], action, "everyone")
            == 200
        )
    _, data = await boss.api("GET", "/admin/releases?view=apps")
    fresh, old = data["releases"]
    assert fresh["agent"] == {"name": "新版本"}
    assert (
        old["agent"] == {"name": LAWYER["name"]} and old["status"] == "retired"
    )
    assert old["id"] == body["releaseId"]
    assert "instructions" not in str(data) and "toolReview" not in str(data)
    await issue(
        boss, body, releaseId=fresh["id"], revision=fresh["publication"]
    )


async def test_app_pages_search_status_and_live_labels(site):
    s = await site()
    boss, alice, body = await setup(s, group=True)
    path = "/admin/apps"
    apps = [await issue(boss, body, name=f"Agent_{i}") for i in range(4)]
    _, page = await boss.api("GET", path + "?limit=2")
    assert [a["id"] for a in page["apps"]] == [apps[3]["id"], apps[2]["id"]]
    assert page["nextBefore"] == apps[2]["id"]
    label = page["apps"][0]["release"]
    assert label["name"] == LAWYER["name"] and label["group"] == "受限的群組"
    assert "token" not in str(page) and "instructions" not in str(page)
    await issue(boss, body, name="AgentX")
    assert (await boss.api("DELETE", path + "/" + apps[1]["id"]))[0] == 200
    _, older = await boss.api(
        "GET", path + "?limit=2&before=" + page["nextBefore"]
    )
    assert [a["id"] for a in older["apps"]] == [apps[1]["id"], apps[0]["id"]]
    assert (
        older["apps"][0]["status"] == "revoked" and older["nextBefore"] is None
    )
    _, found = await boss.api("GET", path + "?q=agent_")
    assert len(found["apps"]) == 4
    _, found = await boss.api("GET", path + "?q=" + apps[1]["id"][-8:])
    assert [a["id"] for a in found["apps"]] == [apps[1]["id"]]
    _, legacy = await boss.api("GET", path)
    assert len(legacy["apps"]) == 5 and "release" not in legacy["apps"][0]
    for bad in (
        "limit=0",
        "limit=51",
        "before=wrong",
        "limit=2&limit=1",
        "q=a&q=b",
        "q=" + "x" * 81,
    ):
        assert (await boss.api("GET", path + "?" + bad))[0] == 400
    assert (await alice.api("GET", path + "?limit=1"))[0] == 403


async def test_issuable_search_and_old_release_labels(site):
    from harness.web import releases

    s = await site()
    boss, alice, body = await setup(s, group=True)
    await issue(boss, body)
    [first] = await queue(boss)
    _, draft = await alice.api("POST", "/agents", {**LAWYER, "name": "會議_A"})
    assert await submit(alice, draft) == 201
    assert (
        await decide(boss, (await queue(boss))[0], "approve", "everyone") == 200
    )
    log = audit.AuditLog.for_project(s.root)
    with sqlite3.connect(log.path) as db:
        db.execute("DROP INDEX IF EXISTS releases_directory")
        db.execute("ALTER TABLE agent_releases DROP COLUMN agent_name")
    db.close()
    releases.ReleaseStore(log)
    releases.ReleaseStore(log)
    path = "/admin/releases?view=issuable"
    _, page = await boss.api("GET", path + "&limit=1")
    [last] = page["releases"]
    assert (
        last["agent"] == {"name": "會議_A"} and page["nextBefore"] == last["id"]
    )
    _, next_page = await boss.api("GET", path + "&limit=1&before=" + last["id"])
    assert (
        next_page["releases"][0]["id"] == first["id"]
        and next_page["nextBefore"] is None
    )
    _, matches = await boss.api("GET", path + "&q=合約")
    assert [r["id"] for r in matches["releases"]] == [first["id"]]
    _, matches = await boss.api("GET", path + "&q=檢查合約條款")
    assert not matches["releases"]
    assert (await alice.api("GET", path))[0] == 403
    assert (await boss.api("DELETE", "/admin/groups/" + first["groupId"]))[
        0
    ] == 200
    _, valid = await boss.api("GET", path)
    assert [r["id"] for r in valid["releases"]] == [last["id"]]
    _, listing = await boss.api("GET", "/admin/apps?limit=1")
    [app] = listing["apps"]
    assert app["status"] == "inactive" and app["release"]["group"] is None
    assert app["release"]["name"] == LAWYER["name"]
    assert (await boss.api("POST", "/admin/apps", body))[0] == 409
