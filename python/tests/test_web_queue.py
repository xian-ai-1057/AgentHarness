"""可選的等待佇列，含真正 HTTP 入口、授權與取消競態。"""

import asyncio

import pytest
from aiohttp.test_utils import TestClient
from aiohttp.test_utils import TestServer

from harness import project
from harness.web import server
from harness.web.capacity import RunCapacity
from tests import conftest
from tests import test_web_accounts
from tests import test_web_services
from tests.test_web_accounts import password_of
from tests.test_web_services import call
from tests.test_web_services import finish
from tests.test_web_services import issue
from tests.test_web_services import setup

site = test_web_accounts.site
fast_hash = test_web_accounts.fast_hash


@pytest.fixture
def limits(monkeypatch):
    monkeypatch.delenv("HARNESS_BASE_URL", raising=False)
    monkeypatch.setenv("HARNESS_MAX_RUNS", "1")
    monkeypatch.setenv("HARNESS_MAX_QUEUED_RUNS", "2")
    monkeypatch.setenv("HARNESS_MAX_QUEUED_PER_OWNER", "2")


async def pause(s, monkeypatch):
    gate = asyncio.Event()
    ws = s.client.server.app[server._WORKSPACE]
    original = ws._model_fn
    seen = []

    async def model(*args):
        seen.append(args[1][-1]["content"])
        await gate.wait()
        async for event in original(*args):
            yield event

    monkeypatch.setattr(ws, "_model_fn", model)
    return ws, gate, seen


async def wait_for_model(seen, count=1):
    # 受理請求不代表背景 task 已進入模型。
    async with asyncio.timeout(3):
        while len(seen) < count:
            await asyncio.sleep(0.01)


async def test_burst_and_order(site, limits, monkeypatch):
    s = await site([conftest.text_response("ok") for _ in range(3)])
    ws, gate, seen = await pause(s, monkeypatch)
    alice = await s.login("alice", password_of("alice"))
    bob = await s.login("bob", password_of("bob"))

    async def send(person, text):
        return await person.api("POST", "/sessions", {"text": text})

    _, a = await send(alice, "one")
    await wait_for_model(seen)
    status, b = await send(bob, "two")
    assert status == 201 and b["activity"]["kind"] == "queued"
    assert (await bob.api("GET", "/sessions/" + b["id"]))[1]["messages"] == [
        {"role": "user", "content": "two"}
    ]
    _, c = await send(alice, "three")
    assert (await send(bob, "four"))[0] == 503
    assert len((await bob.api("GET", "/sessions"))[1]) == 1
    assert seen == ["one"]
    assert ws.capacity.snapshot()["queued"] == 2
    assert (
        await bob.api("POST", f"/sessions/{b['id']}/messages", {"text": "new"})
    )[0] == 409
    gate.set()
    for person, run in ((alice, a), (bob, b), (alice, c)):
        assert (await person.wait_idle(run["id"]))["summary"][
            "status"
        ] == "done"
    assert seen == ["one", "two", "three"]
    metrics = ws.capacity.snapshot()
    assert (
        metrics["peak"] == 1
        and metrics["peakQueued"] == 2
        and metrics["queued"] == metrics["active"] == 0
    )


@pytest.mark.parametrize(
    "action", ["cancel", "revoke", "expire", "timeout", "close", "retire"]
)
async def test_queued_app_never_dispatched(site, limits, monkeypatch, action):
    s = await site([conftest.text_response("ok")])
    boss, _, body = await setup(s)
    a = await issue(boss, body)
    b = await issue(boss, body, canCancel=True)
    ws, gate, seen = await pause(s, monkeypatch)
    first = await (await call(s.client, a, text="one")).json()
    await wait_for_model(seen)
    if action == "timeout":
        ws.capacity.wait_seconds = 0.5
    queued = await (await call(s.client, b, text="two")).json()
    assert queued["queued"] is True
    sid = queued["id"]
    replay = await call(s.client, b, text="two")
    assert replay.status == 200 and await replay.json() == queued
    assert (await call(s.client, b, text="different")).status == 409
    assert (await call(s.client, a, sid)).status == 404
    assert seen == ["one"]
    if action == "close":
        await s.client.close()
        assert ws.capacity.snapshot()["queued"] == ws.capacity.active == 0
        with project.load_project(s.root) as loaded:
            async with TestClient(
                TestServer(server.create_app(loaded, model_fn=s.model))
            ) as client:
                assert await (await call(client, b, text="two")).json() == {
                    "id": sid,
                    "status": "interrupted",
                }
        return
    if action == "revoke":
        assert (await boss.api("DELETE", "/admin/apps/" + b["id"]))[0] == 200
    elif action == "retire":
        [published] = await test_web_services.queue(boss)
        assert await test_web_services.decide(boss, published, "retire") == 200
    elif action == "cancel":
        assert (await call(s.client, b, sid, method="DELETE")).status == 202
        assert (await finish(s.client, b, sid))["status"] == "stopped"
    elif action == "timeout":
        expired = await finish(s.client, b, sid)
        assert expired == {
            "id": sid,
            "status": "stopped",
            "code": "queue_timeout",
        }
        assert await (await call(s.client, b, text="two")).json() == expired
        assert ws.capacity.snapshot()["queueTimeouts"] == 1
    elif action == "expire":
        with ws.services._transaction() as db:
            db.execute(
                "UPDATE service_apps SET expires=0 WHERE id=?", (b["id"],)
            )
    gate.set()
    if action != "retire":
        assert (await finish(s.client, a, first["id"]))["status"] == "done"
    async with asyncio.timeout(3):
        while ws.capacity.snapshot()["queued"] or ws.capacity.active:
            await asyncio.sleep(0.01)
    assert seen == ["one"]
    if action in ("retire", "expire", "revoke"):
        assert (await call(s.client, b, sid)).status == 401


async def test_owner_limit_does_not_block_another_owner(
    site, limits, monkeypatch
):
    monkeypatch.setenv("HARNESS_MAX_RUNS", "2")
    monkeypatch.setenv("HARNESS_MAX_RUNS_PER_APP", "1")
    monkeypatch.setenv("HARNESS_MAX_QUEUED_PER_OWNER", "1")
    s = await site([conftest.text_response("ok") for _ in range(3)])
    boss, _, body = await setup(s)
    a = await issue(boss, body)
    b = await issue(boss, body)
    ws, gate, seen = await pause(s, monkeypatch)
    one = await (await call(s.client, a, text="one")).json()
    await wait_for_model(seen)
    two = await (await call(s.client, a, text="two", key="second")).json()
    assert two.get("queued")
    assert (await call(s.client, a, key="third")).status == 429
    other = await (await call(s.client, b, text="other")).json()
    await wait_for_model(seen, 2)
    assert seen == ["one", "other"]
    gate.set()
    for token, run in ((a, one), (a, two), (b, other)):
        assert (await finish(s.client, token, run["id"]))["status"] == "done"
    assert seen == ["one", "other", "two"]
    assert ws.capacity.peak == 2


@pytest.mark.parametrize("change", [{"role": "member"}, {"disabled": True}])
async def test_account_changed_outside_web(site, limits, monkeypatch, change):
    s = await site(
        [conftest.text_response("ok")],
        users=(("alice", "admin"), ("bob", "admin")),
    )
    ws, gate, seen = await pause(s, monkeypatch)
    alice = await s.login("alice", password_of("alice"))
    bob = await s.login("bob", password_of("bob"))
    await alice.api("POST", "/sessions", {"text": "one"})
    status, body = await bob.api("POST", "/sessions", {"text": "two"})
    assert status == 201 and body["activity"]["kind"] == "queued"
    store = test_web_accounts.store_of(s.root)
    store.update_user(test_web_accounts.user_id(s.root, "bob"), **change)
    gate.set()
    async with asyncio.timeout(3):
        while ws.capacity.active or ws.capacity.snapshot()["queued"]:
            await asyncio.sleep(0.01)
    assert seen == ["one"]


async def test_cancel_after_promotion_before_resume(limits, monkeypatch):
    monkeypatch.setenv("HARNESS_MAX_RUNS", "2")
    monkeypatch.setenv("HARNESS_MAX_RUNS_PER_USER", "1")
    cap = RunCapacity(local=False)
    a, b, aa, bb = [
        cap.start(owner, app=False) for owner in ("a", "b", "a", "b")
    ]
    cap.finish(b)
    assert bb.ready.done() and not aa.ready.done()
    cap.finish(bb)
    assert cap.active == 1 and cap.snapshot()["queued"] == 1
    cap.finish(a)
    assert await cap.wait(aa)
    cap.finish(aa)
    assert cap.active == cap.snapshot()["queued"] == 0


async def test_owner_rotation_preserves_each_queue(limits, monkeypatch):
    monkeypatch.setenv("HARNESS_MAX_QUEUED_RUNS", "6")
    monkeypatch.setenv("HARNESS_MAX_QUEUED_PER_OWNER", "4")
    cap = RunCapacity(local=False)
    first = cap.start("first", app=False)
    a, b, c = [cap.start("app", app=True) for _ in range(3)]
    alice = cap.start("alice", app=False)
    bob = cap.start("bob", app=False)
    cap.finish(first)
    for slot in (a, alice, bob, b, c):
        assert slot.ready.done()
        assert await cap.wait(slot)
        cap.finish(slot)
    assert cap.active == cap.snapshot()["queued"] == 0


@pytest.mark.parametrize("action", ["finish", "revoke", "abort", "timeout"])
async def test_long_poll_only_observes_own_live_job(
    site, limits, monkeypatch, action
):
    s = await site([conftest.text_response("ok")])
    boss, _, body = await setup(s)
    app = await issue(boss, body)
    other = await issue(boss, body)
    ws, gate, seen = await pause(s, monkeypatch)
    sid = (await (await call(s.client, app, text="one")).json())["id"]
    await wait_for_model(seen)
    for invalid in ["11", "-1", "0.5", "1&waitSeconds=2"]:
        assert (
            await call(s.client, app, sid + "?waitSeconds=" + invalid)
        ).status == 400
    async with asyncio.timeout(3):
        assert (
            await call(s.client, other, sid + "?waitSeconds=10")
        ).status == 404
        if action == "timeout":
            r = await call(s.client, app, sid + "?waitSeconds=1")
            assert (await r.json())["status"] == "running"
            assert ws.capacity.active == 1
        else:
            entered = asyncio.Event()
            original = ws.wait_service_result

            async def waiting(*args):
                entered.set()
                return await original(*args)

            monkeypatch.setattr(ws, "wait_service_result", waiting)
            task = asyncio.create_task(
                call(s.client, app, sid + "?waitSeconds=10")
            )
            await entered.wait()
            assert not task.done()
            if action == "revoke":
                assert (await boss.api("DELETE", "/admin/apps/" + app["id"]))[
                    0
                ] == 200
                assert (await task).status == 401
                return
            if action == "abort":
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                assert ws.capacity.active == 1
            else:
                gate.set()
                result = await (await task).json()
                assert result == {"status": "done", "id": sid, "output": "ok"}
        gate.set()
        assert (await finish(s.client, app, sid))["status"] == "done"
        assert seen == ["one"]
