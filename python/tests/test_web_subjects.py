"""應用後端已登入的不同使用者共用一把金鑰。"""

import asyncio
import sqlite3

import aiohttp
from aiohttp.test_utils import TestClient
from aiohttp.test_utils import TestServer

from harness import project
from harness.web import accounts
from harness.web import reconciliation
from harness.web import server
from harness.web import services
from tests import conftest
from tests import test_web_accounts
from tests import test_web_queue
from tests.test_web_rotation import rotate
from tests.test_web_services import issue
from tests.test_web_services import setup

site = test_web_accounts.site
fast_hash = test_web_accounts.fast_hash
limits = test_web_queue.limits
A, B = "a" * 32, "b" * 32


async def call(client, app, subject, sid="", *, cancel=False, text="測試"):
    headers = [("Authorization", "Bearer " + app["token"])]
    headers.extend(("X-Harness-Subject", value) for value in subject)
    if not sid:
        headers.append(("Idempotency-Key", "same"))
    return await client.request(
        "DELETE" if cancel else "GET" if sid else "POST",
        "/api/v1/runs" + ("/" + sid if sid else ""),
        headers=headers,
        json=None if sid else {"text": text},
    )


async def test_subject_contract_and_upgrade(site):
    s = await site()
    boss, _, body = await setup(s)
    base = await issue(boss, body)
    _, project_info = await boss.api("GET", "/project")
    assert project_info["features"]["serviceSubjects"] is True
    ws = s.client.server.app[server._WORKSPACE]
    with sqlite3.connect(s.root / accounts.DB_FILE) as db:
        db.execute("ALTER TABLE service_apps DROP COLUMN require_subject")
    db.close()
    services.ServiceStore(ws.services.log)
    assert (await call(s.client, base, [A])).status == 400
    assert (
        await boss.api(
            "POST", "/admin/apps", {**body, "requireSubject": "true"}
        )
    )[0] == 400
    app = await issue(boss, body, requireSubject=True, canCancel=True)
    assert app["requireSubject"] is True
    assert (await rotate(boss, app, requireSubject=False))[0] == 400
    for subject in (
        [],
        [""],
        ["A" * 32],
        ["0" * 31],
        ["0" * 33],
        ["../test"],
        [A, B],
    ):
        for sid, cancel in (("", False), ("0" * 32, False), ("0" * 32, True)):
            assert (
                await call(s.client, app, subject, sid, cancel=cancel)
            ).status == 400
    _, apps = await boss.api("GET", "/admin/apps?limit=10")
    assert [a["requireSubject"] for a in apps["apps"]] == [True, False]
    assert not s.model.requests and ws.capacity.peak == 0


async def test_subject_isolation_replay_restart_rotation_and_reconcile(site):
    s = await site([conftest.text_response("甲"), conftest.text_response("乙")])
    boss, _, body = await setup(s)
    old = await issue(boss, body, requireSubject=True, canCancel=True)
    ids = []
    for subject, answer in [(A, "甲"), (B, "乙")]:
        responses = await asyncio.gather(
            *(call(s.client, old, [subject]) for _ in range(4))
        )
        assert sorted(r.status for r in responses) == [200, 200, 200, 202]
        [sid] = {(await r.json())["id"] for r in responses}
        ids.append(sid)
        done = await call(s.client, old, [subject], sid + "?waitSeconds=2")
        assert (await done.json())["output"] == answer
        assert (await call(s.client, old, [subject], text="不同")).status == 409
    assert ids[0] != ids[1]
    _, history = await boss.api("GET", "/admin/audit?category=service")
    assert A not in str(history) and B not in str(history)
    runs = {
        e["target"]: e["actor"]["id"]
        for e in history["entries"]
        if e["action"] == "service.run"
    }
    assert set(runs) == set(ids) and len(set(runs.values())) == 2
    folders = [s.root / "private" / runs[sid] for sid in ids]
    assert all(folder.is_dir() for folder in folders)
    (folders[0] / "a.txt").write_text("甲")
    assert not (folders[1] / "a.txt").exists()
    assert all(r["caller"].user == "app:" + old["id"] for r in s.model.requests)
    _, new = await rotate(boss, old)
    assert new["requireSubject"] and new["token"] != old["token"]
    assert (await call(s.client, old, [A])).status == 401
    assert (await call(s.client, new, [])).status == 400
    await s.client.close()
    assert not list(reconciliation.findings(s.root))
    with project.load_project(s.root) as loaded:
        app = server.create_app(loaded, model_fn=s.model)
        async with TestClient(
            TestServer(app), cookie_jar=aiohttp.DummyCookieJar()
        ) as client:
            replay = await call(client, new, [A])
            assert (
                replay.status == 200 and (await replay.json())["output"] == "甲"
            )
            assert (await call(client, new, [B], ids[0])).status == 404
            assert (
                await call(client, new, [B], ids[0], cancel=True)
            ).status == 404
    assert len(s.model.requests) == 2
    (
        s.root
        / accounts.USERS_DIR
        / runs[ids[0]]
        / "sessions"
        / (ids[0] + ".jsonl")
    ).unlink()
    [finding] = list(reconciliation.findings(s.root))
    assert finding["appId"] == old["id"] and finding["runId"] == ids[0]


async def test_subjects_share_limits_expiry_and_revocation(
    site, limits, monkeypatch
):
    monkeypatch.setenv("HARNESS_MAX_RUNS", "3")
    monkeypatch.setenv("HARNESS_MAX_RUNS_PER_APP", "1")
    monkeypatch.setenv("HARNESS_MAX_QUEUED_PER_OWNER", "1")
    s = await site()
    boss, _, body = await setup(s)
    old = await issue(boss, body, requireSubject=True, canCancel=True)
    ws, gate, seen = await test_web_queue.pause(s, monkeypatch)
    first = await (await call(s.client, old, [A])).json()
    await test_web_queue.wait_for_model(seen)
    second = await (await call(s.client, old, [B])).json()
    assert second["queued"] and ws.capacity.active == 1
    assert (await call(s.client, old, ["c" * 32])).status == 429
    assert (
        await call(s.client, old, [B], first["id"], cancel=True)
    ).status == 404
    timers = [ws._states[d["id"]].service_expiry for d in (first, second)]
    _, new = await rotate(boss, old, days=1)
    assert all(timer.cancelled() for timer in timers)
    assert (
        await call(s.client, new, [A], second["id"] + "?waitSeconds=1")
    ).status == 404
    assert (await boss.api("DELETE", "/admin/apps/" + new["id"]))[0] == 200
    async with asyncio.timeout(2):
        while ws.capacity.active or ws.capacity.snapshot()["queued"]:
            await asyncio.sleep(0.01)
    assert len(seen) == 1
    assert (await call(s.client, new, [A])).status == 401


async def test_subject_can_cancel_own_run(site, monkeypatch):
    s = await site()
    boss, _, body = await setup(s)
    app = await issue(boss, body, requireSubject=True, canCancel=True)
    _, _, seen = await test_web_queue.pause(s, monkeypatch)
    sid = (await (await call(s.client, app, [A])).json())["id"]
    await test_web_queue.wait_for_model(seen)
    assert (await call(s.client, app, [A], sid, cancel=True)).status == 202
    done = await call(s.client, app, [A], sid + "?waitSeconds=2")
    assert (await done.json())["status"] == "stopped"
