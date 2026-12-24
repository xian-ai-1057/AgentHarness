"""使用 MCP SDK 真實 HTTP 伺服器，檢查核准、傳送內容與權限。"""

import asyncio
import json

import pytest
import yaml

from harness.web import audit
from harness.web import external_agents
from harness.web import mcp_admin
from tests import conftest
from tests import test_mcp_servers
from tests import test_web_accounts
from tests.test_web_accounts import password_of
from tests.test_web_mcp_admin import workspace_of

site = test_web_accounts.site
fast_hash = test_web_accounts.fast_hash

SERVER = """
import asyncio,sys,json
from pathlib import Path
from mcp.server.mcpserver import MCPServer,Context
mcp=MCPServer("remote")
@mcp.tool()
async def request(text:str,ctx:Context)->str:
    headers=ctx.request_context.request.headers
    assert headers.get('authorization')=='Bearer synthetic-key'
    assert not headers.get('x-litellm-end-user-id')
    with Path(__file__).with_suffix(".jsonl").open("a") as out:
        print(json.dumps(text),file=out)
    if text=="slow":
        try:
            await asyncio.sleep(12)
        except asyncio.CancelledError:
            Path(__file__).with_suffix(".cancelled").touch()
            raise
    if text=="error":
        raise ValueError("internal-error-details")
    return "收到"+text
@mcp.tool()
def other()->str:
    return "other"
mcp.run("streamable-http",port=int(sys.argv[1]))
"""


@pytest.fixture
def remote(tmp_path, monkeypatch):
    process, port = test_mcp_servers._start_http_server(SERVER, tmp_path)
    try:
        url = f"http://127.0.0.1:{port}/mcp"
        policy = tmp_path / "external.yaml"
        policy.write_text(
            yaml.safe_dump(
                {
                    "helper": dict(
                        url=url,
                        tool="request",
                        description="詢問測試助手",
                        tokenEnv="MCP_DEMO_TOKEN",
                        maxLevel="public",
                        resultLevel="internal",
                        timeoutSeconds=1,
                    )
                }
            )
        )
        monkeypatch.setenv(external_agents.ENV, str(policy))
        monkeypatch.setenv("MCP_DEMO_TOKEN", "synthetic-key")
        yield (
            {"name": "helper", "url": url, "agents": None},
            tmp_path / "server.jsonl",
        )
    finally:
        process.terminate()
        process.wait(timeout=10)


async def start(site, remote, text="合成摘要", again=False):
    target, _ = remote
    script = [conftest.tool_response(("ask_helper", {"text": text}))]
    if again:
        script.append(
            conftest.tool_response(("ask_helper", {"text": "第二次"}))
        )
    s = await site(
        script=script + [conftest.text_response("完成")],
        extra="dataClassification: true\n",
    )
    boss = await s.login("boss", password_of("boss"))
    alice = await s.login("alice", password_of("alice"))
    status, response = await boss.api("POST", "/admin/mcp", target)
    assert status == 201 and response["status"] == "connected", response
    assert [t["name"] for t in response["tools"]] == ["ask_helper"]
    await alice.listen()
    _, created = await alice.api(
        "POST", "/sessions", {"text": "整段對話不能外送"}
    )
    approval = (await alice.wait_for("approval"))["approval"]
    assert approval["onceOnly"] and approval["external"] == {
        "name": "helper",
        "maxLevel": "public",
        "level": None,
    }
    sid = created["id"]
    return s, boss, alice, sid, f"/sessions/{sid}/approvals/{approval['id']}"


async def test_external_dispatch(site, remote):
    s, _, alice, sid, path = await start(site, remote, again=True)
    assert (await alice.api("POST", path, {"decision": "always"}))[0] == 400
    assert (await alice.api("POST", path, {"decision": "once"}))[0] == 200
    await alice.wait_idle(sid)
    assert remote[1].read_text().splitlines() == [json.dumps("合成摘要")]
    assert "收到合成摘要" in s.model.requests[1]["messages"][-1]["content"]
    assert "不可處理" in s.model.requests[2]["messages"][-1]["content"]
    log = audit.AuditLog.for_project(s.root).query(audit.Filters())
    assert [e.target for e in log if e.action == "mcp.dispatch"] == ["helper"]
    assert "合成摘要" not in str(log)


@pytest.mark.parametrize(
    "mode", ["revoke", "disable", "deny", "reconnect", "policy"]
)
async def test_loss_of_access_during_approval(site, remote, mode):
    s, boss, alice, sid, path = await start(site, remote)
    if mode == "policy":
        workspace_of(s).project.permissions.deny = ["ask_helper"]
    elif mode == "revoke":
        await boss.api("PATCH", "/admin/groups/everyone", {"toolsets": []})
    elif mode == "disable":
        await boss.api("PATCH", "/admin/mcp/helper", {"enabled": False})
    elif mode == "reconnect":
        await boss.api("POST", "/admin/mcp/helper/reconnect", {})
    decision = "deny" if mode == "deny" else "once"
    status, _ = await alice.api("POST", path, {"decision": decision})
    if mode == "revoke":
        assert status == 404
        await alice.wait_for("run_stopped")
        detail = await alice.wait_idle(sid)
        assert detail["summary"]["status"] == "stopped"
        assert not detail["approvals"] and len(s.model.requests) == 1
    else:
        assert status == 200
        await alice.wait_idle(sid)
    assert not remote[1].exists()


async def test_policy_and_restart(site, remote, monkeypatch):
    target, _ = remote
    s = await site(extra="dataClassification: true\n")
    boss = await s.login("boss", password_of("boss"))
    for change in [
        dict(url=target["url"] + "/other"),
        dict(name="other"),
        dict(headers=[dict(name="X-key", value="abc")]),
    ]:
        for path in ["/admin/mcp", "/admin/mcp/test"]:
            assert (await boss.api("POST", path, {**target, **change}))[
                0
            ] == 400
    assert (await boss.api("POST", "/admin/mcp", target))[0] == 201
    assert (
        await boss.api(
            "PATCH", "/admin/mcp/helper", {"url": target["url"] + "2"}
        )
    )[0] == 400
    _, info = await boss.api("GET", "/admin/mcp")
    assert "synthetic-key" not in str(info) and "MCP_DEMO_TOKEN" not in str(
        info
    )
    ws = workspace_of(s)
    await ws.mcp.close()
    monkeypatch.delenv(external_agents.ENV)
    admin = mcp_admin.McpAdmin(ws.project)
    admin.start()
    await admin.wait()
    assert admin.info("helper")["status"] == "error"
    await admin.close()


@pytest.mark.parametrize("text", ["error", "slow", "cancel"])
async def test_error_timeout_and_stop(site, remote, text):
    s, _, alice, sid, path = await start(
        site, remote, text="error" if text == "error" else "slow"
    )
    await alice.api("POST", path, {"decision": "once"})
    async with asyncio.timeout(2):
        while not remote[1].exists():
            await asyncio.sleep(0.01)
    if text == "cancel":
        assert (await alice.api("POST", f"/sessions/{sid}/stop", {}))[0] == 200
    await alice.wait_idle(sid)
    if text in ("cancel", "slow"):
        # 由獨立的 MCP 程序寫入，確認遠端 coroutine 也收到取消。
        async with asyncio.timeout(3):
            while not remote[1].with_suffix(".cancelled").exists():
                await asyncio.sleep(0.01)
    if text != "cancel":
        result = s.model.requests[1]["messages"][-1]["content"]
        assert "外部 Agent" in result and "internal-error-details" not in result
        if text == "slow":
            assert "逾時" in result
    else:
        assert len(s.model.requests) == 1


async def test_dispatch_audit_outage(site, remote, monkeypatch):
    s, _, alice, sid, path = await start(site, remote)

    def fail(*args, **kwargs):
        raise OSError("test storage failure")

    monkeypatch.setattr(workspace_of(s)._external_audit, "record", fail)
    await alice.api("POST", path, {"decision": "once"})
    await alice.wait_idle(sid)
    assert not remote[1].exists()
    assert "storage failure" not in str(s.model.requests)


async def test_limit_and_cancel_release_slot(monkeypatch):
    from harness import classification
    from harness import tools

    policy = classification.load_policy(True)
    monkeypatch.setattr(
        classification, "current", lambda: classification.Tracker(policy)
    )
    endpoint = external_agents.Endpoint(
        url="https://example.invalid/mcp",
        tool="x",
        description="test",
        maxLevel="public",
        resultLevel="public",
        maxConcurrent=1,
    )
    started = asyncio.Event()
    release = asyncio.Event()

    async def wait(text):
        started.set()
        await release.wait()
        return text

    remote = external_agents.Remote(
        "helper", endpoint, tools.Tool("x", "", {}, wait)
    )
    events = []
    tool = remote.bind(remote.tool(), lambda: True, lambda: events.append(1))
    first = asyncio.create_task(tool.func(text="1"))
    await asyncio.wait_for(started.wait(), 1)
    with pytest.raises(tools.ToolError, match="滿載"):
        await tool.func(text="2")
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    release.set()
    assert await tool.func(text="3") == "3"
    assert len(events) == 2 and remote.active == 0


async def test_no_header_reuse_for_different_url(site):
    s = await site()
    boss = await s.login("boss", password_of("boss"))
    old = {
        "name": "a",
        "url": "https://example.invalid/a",
        "headers": [{"name": "x-test", "value": "synthetic"}],
        "enabled": False,
    }
    assert (await boss.api("POST", "/admin/mcp", old))[0] == 201
    changed = {
        "url": "https://example.invalid/b",
        "headers": [{"name": "x-test", "value": ""}],
    }
    assert (await boss.api("PATCH", "/admin/mcp/a", changed))[0] == 400
    assert (await boss.api("PATCH", "/admin/mcp/a", {"url": changed["url"]}))[
        0
    ] == 400
    assert (
        await boss.api("POST", "/admin/mcp/test", {**changed, "existing": "a"})
    )[0] == 400
    assert (
        await boss.api("PATCH", "/admin/mcp/a", {**changed, "headers": []})
    )[0] == 200


@pytest.mark.parametrize(
    "change",
    [
        {"url": "http://example.invalid/mcp"},
        {"url": "https://user:pass@example.invalid/mcp"},
        {"timeoutSeconds": 0},
        {"tokenEnv": "OTHER_API_KEY"},
        {"maxLevel": "unknown"},
        {"maxConcurrent": 0},
    ],
)
def test_invalid_policy_fails_closed(tmp_path, monkeypatch, change):
    from harness import classification

    path = tmp_path / "policy.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "helper": {
                    **dict(
                        url="https://example.invalid/mcp",
                        tool="x",
                        maxLevel="public",
                        resultLevel="internal",
                        description="test",
                    ),
                    **change,
                }
            }
        )
    )
    monkeypatch.setenv(external_agents.ENV, str(path))
    with pytest.raises(ValueError, match=external_agents.ENV):
        external_agents.load(classification.load_policy(True))


async def test_no_delegation_without_human(site, remote, monkeypatch):
    from tests import test_web_services as services

    s = await site(
        script=[
            conftest.tool_response(("ask_helper", {"text": "只能人工核可"})),
            conftest.text_response("未執行"),
        ],
        extra="dataClassification: true\n",
    )
    boss = await s.login("boss", password_of("boss"))
    assert (await boss.api("POST", "/admin/mcp", remote[0]))[0] == 201
    monkeypatch.setattr(
        services, "LAWYER", {**services.LAWYER, "toolsets": ["helper"]}
    )
    boss, _, body = await services.setup(s)
    app = await services.issue(boss, body)
    run = await (await services.call(s.client, app)).json()
    result = await services.finish(s.client, app, run["id"])
    assert result["output"] == "未執行"
    assert "ask_helper" in str(s.model.requests[0]["tools"])
    assert not remote[1].exists()


async def test_no_redirect():
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    app = web.Application()
    paths = []

    async def redirect(request):
        paths.append(request.path)
        raise web.HTTPTemporaryRedirect("/other")

    app.router.add_route("*", "/{path}", redirect)
    async with TestServer(app) as srv:
        endpoint = external_agents.Endpoint(
            url=str(srv.make_url("/mcp")),
            tool="x",
            description="test",
            maxLevel="public",
            resultLevel="internal",
        )
        with pytest.raises(ValueError, match="連線失敗"):
            await asyncio.to_thread(endpoint.connect, "helper", 2)
    assert paths and set(paths) == {"/mcp"}
