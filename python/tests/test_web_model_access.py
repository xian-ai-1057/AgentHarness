"""中台模型清單在併發、撤權與重設連線時的行為。"""

import asyncio

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from harness import model_catalog
from tests import conftest
from tests import test_web_accounts
from tests import test_web_services as apps
from tests.test_web_accounts import password_of
from tests.test_web_litellm import MODELS
from tests.test_web_litellm import names
from tests.test_web_mcp_admin import workspace_of

site = test_web_accounts.site
fast_hash = test_web_accounts.fast_hash


@pytest.fixture
async def gateway(monkeypatch):
    calls = []

    async def models(request):
        user = request.headers.get("x-litellm-end-user-id", "")
        if user:
            calls.append(user)
            await asyncio.sleep(0.05)
        name = "small-model" if user == "alice" else "base-model"
        return web.json_response({"data": [{"id": name}]})

    app = web.Application()
    app.router.add_get("/v1/models", models)
    async with TestServer(app) as srv:
        monkeypatch.setenv("HARNESS_BASE_URL", str(srv.make_url("/v1")))
        monkeypatch.setenv("HARNESS_API_KEY", "synthetic-key")
        monkeypatch.setenv("NO_PROXY", "127.0.0.1")
        monkeypatch.setenv("no_proxy", "127.0.0.1")
        yield calls


async def test_burst_one_lookup_per_identity(site, gateway, monkeypatch):
    monkeypatch.setenv("HARNESS_MAX_RUNS_PER_APP", "20")
    s = await site(
        [conftest.text_response("ok") for _ in range(20)], extra=MODELS
    )
    boss, alice, body = await apps.setup(s)
    app = await apps.issue(boss, body)
    requests = [apps.call(s.client, app, key=f"request-{i}") for i in range(20)]
    results = await asyncio.gather(
        *requests, *(alice.api("GET", "/project") for _ in range(10))
    )
    assert all(r.status == 202 for r in results[:20])
    assert all(names(info) == ["small-model"] for _, info in results[20:])
    for r in results[:20]:
        assert (await apps.finish(s.client, app, (await r.json())["id"]))[
            "status"
        ] == "done"
    assert sorted(gateway) == ["alice", "app:" + app["id"]]


async def test_direct_chat_checks_catalog_without_project(site, gateway):
    s = await site([conftest.text_response("ok")], extra=MODELS)
    alice = await s.login("alice", password_of("alice"))
    status, body = await alice.api("POST", "/sessions", {"text": "hello"})
    assert status == 201
    await alice.wait_idle(body["id"])
    assert [r["model"] for r in s.model.requests] == ["small-model"]
    assert gateway == ["alice"]


async def test_old_response_cannot_replace_new_catalog(
    site, gateway, monkeypatch
):
    pending = asyncio.Event()
    release = asyncio.Event()

    async def fetch(*args, **kwargs):
        if not pending.is_set():
            pending.set()
            await release.wait()
            name = "big-model"
        else:
            name = "small-model"
        return [model_catalog.ModelChoice(name, name)]

    monkeypatch.setattr(model_catalog, "list_models", fetch)
    s = await site(extra=MODELS)
    alice = await s.login("alice", password_of("alice"))
    async with asyncio.timeout(4):
        task = asyncio.create_task(alice.api("GET", "/project"))
        await pending.wait()
        workspace_of(s).forget_model_access()
        _, now = await alice.api("GET", "/project")
        release.set()
        _, old = await task
        _, latest = await alice.api("GET", "/project")
    assert names(now) == names(old) == names(latest) == ["small-model"]


@pytest.mark.parametrize("mode", ["empty", "unknown", "down", "missing"])
async def test_strict_catalog_denies_before_dispatch(
    site, gateway, monkeypatch, mode
):
    monkeypatch.setenv("HARNESS_REQUIRE_MODEL_LIST", "1")

    async def fetch(*args, **kwargs):
        if mode == "down":
            raise model_catalog.CatalogError("offline")
        if mode == "unknown":
            return [model_catalog.ModelChoice("other", "other")]
        return []

    if mode == "missing":
        monkeypatch.delenv("HARNESS_BASE_URL")
    monkeypatch.setattr(model_catalog, "list_models", fetch)
    s = await site([conftest.text_response("never")], extra=MODELS)
    alice = await s.login("alice", password_of("alice"))
    status, info = await alice.api("GET", "/project")
    assert status == 200 and names(info) == []
    status, _ = await alice.api("POST", "/sessions", {"text": "hello"})
    assert status == 403
    assert not s.model.requests


@pytest.mark.parametrize("classified", [False, True])
async def test_expiry_while_waiting_for_approval(
    site, gateway, monkeypatch, classified
):
    monkeypatch.setenv("HARNESS_REQUIRE_MODEL_LIST", "1")
    monkeypatch.setenv("HARNESS_MODEL_ACCESS_TTL_SECONDS", "1")
    allowed = ["small-model"]
    queries = []

    async def fetch(*args, **kwargs):
        queries.append(allowed[0])
        return [model_catalog.ModelChoice(name, name) for name in allowed]

    monkeypatch.setattr(model_catalog, "list_models", fetch)
    s = await site(
        [
            conftest.tool_response(test_web_accounts.WRITE),
            conftest.text_response("never"),
        ],
        extra=MODELS + ("dataClassification: true\n" if classified else ""),
    )
    alice = await s.login("alice", password_of("alice"))
    await alice.listen()
    _, created = await alice.api("POST", "/sessions", {"text": "test"})
    sid = created["id"]
    approval = (await alice.wait_for("approval"))["approval"]
    allowed[:] = ["big-model"]
    await asyncio.sleep(1.05)
    status, _ = await alice.api(
        "POST",
        f"/sessions/{sid}/approvals/{approval['id']}",
        {"decision": "deny"},
    )
    assert status == 200
    detail = await alice.wait_idle(sid)
    assert detail["summary"]["status"] == "error"
    assert queries == ["small-model", "big-model"]
    assert [r["model"] for r in s.model.requests] == ["small-model"]


async def test_cancel_lookup_wakes_next_waiter(site, gateway, monkeypatch):
    entered = asyncio.Event()

    async def fetch(*args, **kwargs):
        if not entered.is_set():
            entered.set()
            await asyncio.Event().wait()
        return [model_catalog.ModelChoice("small-model", "small-model")]

    monkeypatch.setattr(model_catalog, "list_models", fetch)
    s = await site(extra=MODELS)
    ws = workspace_of(s)
    user = test_web_accounts.store_of(s.root).find_user("alice")
    async with asyncio.timeout(3):
        first = asyncio.create_task(ws.refresh_model_access(user))
        await entered.wait()
        next_task = asyncio.create_task(ws.refresh_model_access(user))
        await asyncio.sleep(0)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        await next_task
        assert names(ws.project_info(user)) == ["small-model"]


async def test_revoked_app_during_lookup_does_not_dispatch(
    site, gateway, monkeypatch
):
    entered = asyncio.Event()
    release = asyncio.Event()

    async def fetch(*args, **kwargs):
        entered.set()
        await release.wait()
        return [model_catalog.ModelChoice("base-model", "base-model")]

    monkeypatch.setattr(model_catalog, "list_models", fetch)
    s = await site(extra=MODELS)
    boss, _, body = await apps.setup(s)
    app = await apps.issue(boss, body)
    async with asyncio.timeout(4):
        request = asyncio.create_task(apps.call(s.client, app))
        await entered.wait()
        assert (await boss.api("DELETE", "/admin/apps/" + app["id"]))[0] == 200
        release.set()
        assert (await request).status == 401
    assert not s.model.requests


async def test_context_windows_changed_during_fetch(site, gateway, monkeypatch):
    entered = asyncio.Event()
    release = asyncio.Event()

    async def windows():
        if not entered.is_set():
            entered.set()
            await release.wait()
            return {"old": 8192}
        return {"new": 16384}

    monkeypatch.setattr(model_catalog, "context_windows", windows)
    s = await site(extra=MODELS)
    ws = workspace_of(s)
    async with asyncio.timeout(4):
        first = asyncio.create_task(ws._context_windows())
        await entered.wait()
        ws.forget_model_access()
        assert await ws._context_windows() == {"new": 16384}
        release.set()
        assert await first == {"new": 16384}
        assert await ws._context_windows() == {"new": 16384}


async def test_strict_api_outage_keeps_completed_result(
    site, gateway, monkeypatch
):
    monkeypatch.setenv("HARNESS_REQUIRE_MODEL_LIST", "1")
    s = await site([conftest.text_response("ok")], extra=MODELS)
    boss, _, body = await apps.setup(s)
    app = await apps.issue(boss, body)
    start = await apps.call(s.client, app)
    assert start.status == 202
    sid = (await start.json())["id"]
    original = await apps.finish(s.client, app, sid)
    assert original["status"] == "done"

    async def unavailable(*args, **kwargs):
        raise model_catalog.CatalogError("offline")

    monkeypatch.setattr(model_catalog, "list_models", unavailable)
    workspace_of(s).forget_model_access()
    assert (await apps.call(s.client, app, key="new")).status == 403
    repeat = await apps.call(s.client, app)
    assert repeat.status == 200 and await repeat.json() == original
    assert len(s.model.requests) == 1
