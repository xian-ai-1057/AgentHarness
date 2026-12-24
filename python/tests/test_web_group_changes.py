"""群組變更時，用真正的 Web 核准、排隊與應用入口驗證。"""

import asyncio

import pytest

from harness import loop
from harness.web import server
from tests import conftest
from tests import test_web_accounts
from tests import test_web_queue
from tests import test_web_services as apps
from tests.test_web_accounts import WRITE
from tests.test_web_accounts import private
from tests.test_web_accounts import user_id
from tests.test_web_releases import actors

site = test_web_accounts.site
fast_hash = test_web_accounts.fast_hash
limits = test_web_queue.limits


@pytest.mark.parametrize(
    "change",
    ["group", "member", "delete", "overlap", "rename", "grant", "admin"],
)
async def test_change_during_approval(site, change):
    s = await site(
        [conftest.tool_response(WRITE), conftest.text_response("好")]
    )
    boss, alice, _ = await actors(s)
    owner = "boss" if change == "admin" else "alice"
    person = boss if change == "admin" else alice
    uid = user_id(s.root, owner)
    await boss.api("PATCH", "/admin/groups/everyone", {"toolsets": []})
    body = {"members": [uid], "name": "檔案", "toolsets": ["files"]}
    _, group = await boss.api("POST", "/admin/groups", body)
    if change == "overlap":
        await boss.api("POST", "/admin/groups", {**body, "name": "第二組"})
    await person.listen()
    _, chat = await person.api("POST", "/sessions", {"text": "寫"})
    sid = chat["id"]
    approval = (await person.wait_for("approval"))["approval"]["id"]
    path = "/admin/groups/" + group["id"]
    if change == "member":
        status, _ = await boss.api(
            "PUT", f"/admin/users/{uid}/groups", {"groups": []}
        )
    elif change == "delete":
        status, _ = await boss.api("DELETE", path)
    else:
        update = {
            "rename": {"name": "新名稱"},
            "grant": {"toolsets": None},
        }.get(change, {"toolsets": []})
        status, _ = await boss.api("PATCH", path, update)
    assert status == 200
    status, _ = await person.api(
        "POST", f"/sessions/{sid}/approvals/{approval}", {"decision": "once"}
    )
    done = await person.wait_idle(sid)
    written = (private(s.root, uid) / "a.md").exists()
    if change in ("group", "member", "delete"):
        assert not written
        assert status == 404 and done["summary"]["status"] == "stopped"
        assert not done["approvals"]
        assert len(s.model.requests) == 1
        _, second = await person.api("POST", "/sessions", {"text": "檢查"})
        await person.wait_idle(second["id"])
        assert all(
            t["function"]["name"] != "write_file"
            for t in s.model.requests[-1]["tools"]
        )
    else:
        assert status == 200 and written


async def test_queued_revocation_releases_place_immediately(
    site, limits, monkeypatch
):
    s = await site([conftest.text_response("ok")])
    boss, alice, bob = await actors(s)
    ws, gate, seen = await test_web_queue.pause(s, monkeypatch)
    _, first = await boss.api("POST", "/sessions", {"text": "one"})
    await test_web_queue.wait_for_model(seen)
    _, queued = await alice.api("POST", "/sessions", {"text": "two"})
    assert queued["activity"]["kind"] == "queued"
    await boss.api("PATCH", "/admin/groups/everyone", {"agents": []})
    await asyncio.sleep(0)
    assert ws.capacity.snapshot()["queued"] == 0 and ws.capacity.active == 1
    assert (await alice.wait_idle(queued["id"]))["summary"][
        "status"
    ] == "stopped"
    assert (await bob.api("POST", "/sessions", {"text": "three"}))[0] == 403
    gate.set()
    await boss.wait_idle(first["id"])
    assert seen == ["one"]


async def test_application_only_loses_its_own_group(site, limits, monkeypatch):
    s = await site([conftest.text_response("ok")])
    boss, _, body = await apps.setup(s, group=True)
    key = await apps.issue(boss, body)
    [release] = await apps.queue(boss)
    path = "/admin/groups/" + release["groupId"]
    await boss.api("PATCH", path, {"toolsets": ["files"]})
    ws, gate, seen = await test_web_queue.pause(s, monkeypatch)
    runs = []
    for name in ("one", "two"):
        runs.append(
            (
                await (
                    await apps.call(s.client, key, key=name, text=name)
                ).json()
            )["id"]
        )
    await test_web_queue.wait_for_model(seen)
    await boss.api("PATCH", "/admin/groups/everyone", {"toolsets": []})
    assert ws.capacity.active == 1 and ws.capacity.snapshot()["queued"] == 1
    assert (await boss.api("PATCH", path, {"toolsets": []}))[0] == 200
    gate.set()
    for sid in runs:
        assert (await apps.finish(s.client, key, sid))["status"] == "stopped"
    assert seen == ["one"] and ws.capacity.active == 0


async def test_no_full_roster_on_chat(site, monkeypatch):
    s = await site([conftest.text_response("ok")])
    _, alice, _ = await actors(s)
    store = s.client.server.app[server._WORKSPACE]._groups

    def reject():
        raise AssertionError("單一對話不應載入全站成員清單")

    monkeypatch.setattr(store, "list_groups", reject)
    _, created = await alice.api("POST", "/sessions", {"text": "hello"})
    await alice.wait_idle(created["id"])
    assert len(s.model.requests) == 1


async def test_ontology_group_name_removed_during_run(site, monkeypatch):
    def prepare(root):
        (root / "ontology").mkdir()
        (root / "ontology" / "demo.yaml").write_text("module: demo\n")

    s = await site([conftest.text_response("end")], prepare=prepare)
    boss, alice, _ = await actors(s)
    uid = user_id(s.root, "alice")
    _, g = await boss.api(
        "POST", "/admin/groups", {"name": "old", "members": [uid]}
    )
    ws, gate, seen = await test_web_queue.pause(s, monkeypatch)
    _, chat = await alice.api("POST", "/sessions", {"text": "test"})
    await test_web_queue.wait_for_model(seen)
    state = ws._states[chat["id"]]
    assert {"old", g["id"], "everyone"} <= state.run_ontology_groups
    assert (
        await boss.api("PATCH", "/admin/groups/" + g["id"], {"name": "new"})
    )[0] == 200
    gate.set()
    assert (await alice.wait_idle(chat["id"]))["summary"]["status"] == "stopped"
    assert not state.run_ontology_groups and state.run_access is None


@pytest.mark.parametrize("late_result", ["text", "tool", "empty", "error"])
async def test_revocation_discards_late_model_output(
    site, monkeypatch, late_result
):
    policy = "dataClassification: true\n" if late_result == "tool" else ""
    s = await site([], extra=policy)
    boss, alice, _ = await actors(s)
    await alice.listen()
    started = asyncio.Event()
    ws = s.client.server.app[server._WORKSPACE]

    async def late(*args):
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            pass
        if late_result == "text":
            yield "late-output"
            yield conftest.text_response("late-output")
        elif late_result == "tool":
            yield conftest.tool_response(WRITE)
        elif late_result == "error":
            raise RuntimeError("late-output")

    monkeypatch.setattr(ws, "_model_fn", late)
    _, chat = await alice.api("POST", "/sessions", {"text": "test"})
    await asyncio.wait_for(started.wait(), 3)
    status, _ = await boss.api(
        "PATCH", "/admin/groups/everyone", {"toolsets": []}
    )
    assert status == 200
    done = await alice.wait_idle(chat["id"])
    assert "late-output" not in str(done)
    assert done["summary"]["status"] == "stopped"
    assert not done["approvals"] and ws.capacity.active == 0
    await alice.wait_for("run_stopped")
    assert "late-output" not in str(alice.events)
    assert not any(e["type"] in ("approval", "tool_call") for e in alice.events)
    assert not any(m["role"] == "assistant" for m in done["messages"])


async def test_revocation_between_approval_and_dispatch(site, monkeypatch):
    s = await site([conftest.tool_response(WRITE)])
    _, alice, _ = await actors(s)
    await alice.listen()
    ws = s.client.server.app[server._WORKSPACE]
    authorize = loop._authorize
    revoked = asyncio.Event()

    async def revoke_after_approval(*args):
        result = await authorize(*args)
        assert result is None

        # 同批工具可能已完成授權，卻尚未開始執行。
        def revoke():
            ws.update_group("everyone", {"toolsets": []})
            revoked.set()

        asyncio.get_running_loop().call_soon(revoke)
        return result

    monkeypatch.setattr(loop, "_authorize", revoke_after_approval)
    _, chat = await alice.api("POST", "/sessions", {"text": "寫"})
    sid = chat["id"]
    approval = (await alice.wait_for("approval"))["approval"]["id"]
    await alice.api(
        "POST", f"/sessions/{sid}/approvals/{approval}", {"decision": "once"}
    )
    await asyncio.wait_for(revoked.wait(), 3)
    await alice.wait_for("run_stopped")
    assert not (private(s.root, user_id(s.root, "alice")) / "a.md").exists()
