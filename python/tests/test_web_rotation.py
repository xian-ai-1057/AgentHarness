"""同一應用換鑰的競態、權限及去重。"""

import asyncio
import sqlite3
import time

import aiohttp
from aiohttp.test_utils import TestClient
from aiohttp.test_utils import TestServer

from harness import project
from harness.web import accounts
from harness.web import server
from harness.web import services
from tests import conftest
from tests import test_web_accounts
from tests import test_web_queue
from tests.test_web_releases import decide
from tests.test_web_releases import queue
from tests.test_web_services import call
from tests.test_web_services import finish
from tests.test_web_services import issue
from tests.test_web_services import setup

site = test_web_accounts.site
fast_hash = test_web_accounts.fast_hash
limits = test_web_queue.limits


async def rotate(boss, app, **changes):
    return await boss.api(
        "POST",
        "/admin/apps/" + app["id"] + "/rotate",
        {"keyVersion": 1, **changes},
    )


async def test_rotate_preserves_identity_and_replay_after_restart(site):
    s = await site([conftest.text_response("一次")])
    boss, alice, body = await setup(s)
    old = await issue(boss, body)
    sid = (await (await call(s.client, old)).json())["id"]
    result = await finish(s.client, old, sid)
    assert result["output"] == "一次"
    assert (await rotate(alice, old))[0] == 403
    for changes in (
        {"days": 0},
        {"days": True},
        {"days": 91},
        {"days": None},
        {"keyVersion": True},
        {"canCancel": True},
        {"releaseId": "other"},
    ):
        assert (await rotate(boss, old, **changes))[0] == 400
    responses = await asyncio.gather(rotate(boss, old), rotate(boss, old))
    assert sorted(status for status, _ in responses) == [200, 409]
    new = next(data for status, data in responses if status == 200)
    assert new["token"] != old["token"]
    assert new["id"] == old["id"] and new["expiresAt"] == old["expiresAt"]
    assert new["keyVersion"] == 2
    for method in ("GET", "DELETE"):
        assert (await call(s.client, old, sid, method=method)).status == 401
    assert (await call(s.client, old)).status == 401
    assert (await call(s.client, new, sid, method="DELETE")).status == 403
    assert (await call(s.client, new, text="不同")).status == 409
    assert await (await call(s.client, new)).json() == result
    _, listing = await boss.api("GET", "/admin/apps")
    [item] = listing["apps"]
    assert item["keyVersion"] == 2 and item["status"] == "active"
    _, log = await boss.api("GET", "/admin/audit?category=service")
    [entry] = [e for e in log["entries"] if e["action"] == "service.rotate"]
    assert entry["target"] == old["id"] and entry["detail"]["keyVersion"] == 2
    assert "token_hash" not in str(listing)
    for token in (old["token"], new["token"]):
        assert token not in str((log, listing))
        assert token.encode() not in (s.root / accounts.DB_FILE).read_bytes()
    await s.client.close()
    with project.load_project(s.root) as loaded:
        async with TestClient(
            TestServer(server.create_app(loaded, model_fn=s.model)),
            cookie_jar=aiohttp.DummyCookieJar(),
        ) as client:
            assert (await call(client, old)).status == 401
            replay = await call(client, new)
            assert replay.status == 200 and await replay.json() == result
            assert len(s.model.requests) == 1


async def test_rotate_cannot_revive_inactive_apps(site):
    s = await site()
    boss, _, body = await setup(s)
    expired, revoked, retired = [await issue(boss, body) for _ in range(3)]
    with sqlite3.connect(s.root / accounts.DB_FILE) as db:
        db.execute(
            "UPDATE service_apps SET expires=0 WHERE id=?", (expired["id"],)
        )
    assert (await rotate(boss, expired, days=30))[0] == 409
    assert (await boss.api("DELETE", "/admin/apps/" + revoked["id"]))[0] == 200
    assert (await rotate(boss, revoked, days=30))[0] == 409
    assert await decide(boss, (await queue(boss))[0], "retire") == 200
    assert (await rotate(boss, retired, days=30))[0] == 409
    assert await decide(boss, (await queue(boss))[0], "restore") == 200
    assert (await rotate(boss, retired, days=30))[0] == 409


async def test_rotate_migrates_and_rolls_back_with_audit(site, monkeypatch):
    s = await site([conftest.text_response("ok")])
    boss, _, body = await setup(s)
    old = await issue(boss, body)
    with sqlite3.connect(s.root / accounts.DB_FILE) as db:
        db.execute("ALTER TABLE service_apps DROP COLUMN key_version")
    log = s.client.server.app[server._AUDIT]
    services.ServiceStore(log)

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("no space")

    with monkeypatch.context() as m:
        m.setattr(log, "record_in", fail)
        assert (await rotate(boss, old))[0] == 503
    result = await call(s.client, old)
    assert result.status == 202
    assert (await rotate(boss, old))[0] == 200
    assert log.verify()["ok"]


async def test_old_key_waiting_on_model_access_cannot_submit(site, monkeypatch):
    s = await site()
    boss, _, body = await setup(s)
    old = await issue(boss, body)
    entered = asyncio.Event()
    release = asyncio.Event()

    async def wait(user):
        entered.set()
        await release.wait()

    ws = s.client.server.app[server._WORKSPACE]
    monkeypatch.setattr(ws, "refresh_model_access", wait)
    async with asyncio.timeout(4):
        pending = asyncio.create_task(call(s.client, old))
        await entered.wait()
        assert (await rotate(boss, old))[0] == 200
        release.set()
        assert (await pending).status == 401
    assert not s.model.requests and ws.capacity.peak == 0


async def test_rotation_keeps_active_and_queued_jobs_but_not_old_poll(
    site, monkeypatch, limits
):
    s = await site([conftest.text_response("ok") for _ in range(2)])
    boss, _, body = await setup(s)
    old = await issue(boss, body, canCancel=True)
    ws, gate, seen = await test_web_queue.pause(s, monkeypatch)
    first = await (await call(s.client, old)).json()
    await test_web_queue.wait_for_model(seen)
    second = await (await call(s.client, old, key="next", text="第二筆")).json()
    assert second["queued"]
    waiting = asyncio.Event()
    before = ws.wait_service_result

    async def observe(*args):
        waiting.set()
        return await before(*args)

    monkeypatch.setattr(ws, "wait_service_result", observe)
    async with asyncio.timeout(5):
        poll = asyncio.create_task(
            call(s.client, old, first["id"] + "?waitSeconds=10")
        )
        await waiting.wait()
        states = [ws._states[item["id"]] for item in (first, second)]
        timers = [state.service_expiry for state in states]
        status, new = await rotate(boss, old, days=2)
        assert status == 200
        assert abs(new["expiresAt"] / 1000 - time.time() - 2 * 86400) < 5
        assert all(timer.cancelled() for timer in timers)
        for state in states:
            remaining = (
                state.service_expiry.when() - asyncio.get_running_loop().time()
            )
            assert abs(remaining - 2 * 86400) < 5
        assert (
            await call(s.client, old, second["id"], method="DELETE")
        ).status == 401
        assert (
            await (await call(s.client, new, key="next", text="第二筆")).json()
            == second
        )
        assert ws.capacity.active == 1 and ws.capacity.snapshot()["queued"] == 1
        gate.set()
        assert (await poll).status == 401
        for item in (first, second):
            assert (await finish(s.client, new, item["id"]))["status"] == "done"
    assert seen == ["私密問題", "第二筆"]


async def test_admin_signed_out_during_rotation(site, monkeypatch):
    s = await site()
    boss, _, body = await setup(s)
    old = await issue(boss, body)
    original = server._body

    async def logout(request):
        data = await original(request)
        request.app[server._ACCOUNTS].end_login(request.cookies[server.COOKIE])
        return data

    monkeypatch.setattr(server, "_body", logout)
    assert (await rotate(boss, old))[0] == 403
    assert (await call(s.client, old, "0" * 32)).status == 404
