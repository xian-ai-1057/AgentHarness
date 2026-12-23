"""帳號模式的閒置對話全文快取。"""

import asyncio

import pytest

from harness import sessions
from harness.web import server
from harness.web import workspace
from tests import conftest
from tests import test_web_accounts
from tests import test_web_releases as releases
from tests.test_web_services import setup

site = test_web_accounts.site
fast_hash = test_web_accounts.fast_hash


@pytest.fixture(autouse=True)
def one_history(monkeypatch):
    monkeypatch.setattr(workspace, "_IDLE_HISTORY_LIMIT", 1)


async def run(user, text, **options):
    status, created = await user.api(
        "POST", "/sessions", {"text": text, **options}
    )
    assert status == 201
    return await user.wait_idle(created["id"])


async def test_history_reopens_searches_and_preserves_feedback(
    site, monkeypatch
):
    s = await site(
        [conftest.text_response(x) for x in ("needle", "other", "continued")]
    )
    _, alice, bob = await releases.actors(s)
    ws = s.client.server.app[server._WORKSPACE]
    original = await run(alice, "first")
    sid = original["summary"]["id"]
    path = "/sessions/" + sid
    vote = {"rating": "up"}
    assert (
        await alice.api(
            "PUT", path + "/feedback", {"index": 1, "feedback": vote}
        )
    )[0] == 200
    _, original = await alice.api("GET", path)
    other = (await run(alice, "second"))["summary"]["id"]
    assert list(ws._idle) == [other]
    assert isinstance(ws._states[sid].history, workspace._StoredHistory)
    with monkeypatch.context() as change:
        change.setattr(
            sessions, "load", lambda *args: pytest.fail("清單不能重讀全文")
        )
        _, summaries = await alice.api("GET", "/sessions")
        assert original["summary"] in summaries
        assert (await bob.api("GET", path))[0] == 404
    _, found = await alice.api("GET", "/sessions/search?q=needle")
    assert [item["id"] for item in found] == [sid]
    assert list(ws._idle) == [other]
    assert (await alice.api("GET", path))[1] == original
    assert list(ws._idle) == [sid]
    await alice.api("GET", "/sessions/" + other)
    assert (await alice.api("POST", path + "/messages", {"text": "more"}))[
        0
    ] == 202
    result = await alice.wait_idle(sid)
    assert [m["content"] for m in result["messages"]] == [
        "first",
        "needle",
        "more",
        "continued",
    ]
    assert result["feedback"] == original["feedback"]
    assert (await alice.api("DELETE", path))[0] == 200
    assert sid not in ws._idle and sid not in ws._states


async def test_history_rechecks_retired_agent(site):
    s = await site([conftest.text_response("ok") for _ in range(2)])
    boss, alice, _ = await setup(s)
    [team] = await releases.visible(alice)
    sid = (await run(alice, "question", agent=team["name"]))["summary"]["id"]
    await run(boss, "new")
    ws = s.client.server.app[server._WORKSPACE]
    assert isinstance(ws._states[sid].history, workspace._StoredHistory)
    [item] = await releases.queue(boss)
    assert await releases.decide(boss, item, "retire") == 200
    assert (
        await alice.api("POST", f"/sessions/{sid}/messages", {"text": "more"})
    )[0] == 403
    assert len(s.model.requests) == 2


async def test_history_keeps_waiting_approvals_pinned(site):
    s = await site(
        [
            conftest.tool_response(test_web_accounts.WRITE),
            conftest.text_response("b"),
            conftest.text_response("c"),
            conftest.text_response("ok"),
        ]
    )
    _, alice, bob = await releases.actors(s)
    ws = s.client.server.app[server._WORKSPACE]
    first = await run(alice, "write")
    sid = first["summary"]["id"]
    [approval] = first["approvals"]
    await run(bob, "b")
    await run(bob, "c")
    assert sid not in ws._idle
    assert isinstance(ws._states[sid].history, sessions.Session)
    path = f"/sessions/{sid}/approvals/{approval['id']}"
    assert (await alice.api("POST", path, {"decision": "once"}))[0] == 200
    assert (await alice.wait_idle(sid))["summary"]["status"] == "done"
    assert list(ws._idle) == [sid]


@pytest.mark.parametrize("missing", [False, True])
async def test_history_does_not_continue_incomplete_file(site, missing):
    s = await site([conftest.text_response("ok") for _ in range(2)])
    _, alice, _ = await releases.actors(s)
    ws = s.client.server.app[server._WORKSPACE]
    sid = (await run(alice, "first"))["summary"]["id"]
    await run(alice, "other")
    history = ws._states[sid].history
    assert isinstance(history, workspace._StoredHistory)
    if missing:
        history.path.unlink()
    else:
        history.path.write_text("")
    assert (
        await alice.api("POST", f"/sessions/{sid}/messages", {"text": "more"})
    )[0] == (503 if missing else 409)
    assert len(s.model.requests) == 2


async def test_history_keeps_unsaved_messages(site, monkeypatch):
    s = await site([conftest.text_response("ok") for _ in range(2)])
    _, alice, _ = await releases.actors(s)
    ws = s.client.server.app[server._WORKSPACE]
    sid = (await run(alice, "first"))["summary"]["id"]
    history = ws._states[sid].session
    with monkeypatch.context() as change:
        change.setattr(history, "path", s.root)
        with pytest.raises(IsADirectoryError):
            history.append({"role": "user", "content": "unsaved"})
    await run(alice, "other")
    assert ws._states[sid].session.messages[-1]["content"] == "unsaved"


async def test_batched_search_skips_deleted_matches(site, monkeypatch):
    s = await site()
    _, alice, _ = await releases.actors(s)
    ws = s.client.server.app[server._WORKSPACE]
    user = test_web_accounts.store_of(s.root).find_user("alice")
    for _ in range(7):
        session = sessions.create(ws._sessions_dir(user.id))
        session.append({"role": "user", "content": "match"})
    before = ws.search(user, "match")
    assert len(before) == 7
    assert (await alice.api("GET", "/sessions/search?q=match"))[1] == before
    first = before[0]["id"]
    last = before[-1]["id"]
    batches = ws._search_batches

    def scan(states, query):
        iterator = batches(states, query)
        initial = next(iterator)
        loop = asyncio.get_running_loop()
        loop.call_soon(ws.delete, user, first)
        loop.call_soon(ws.delete, user, last)
        yield initial
        assert first not in ws._states and last not in ws._states
        yield from iterator

    monkeypatch.setattr(ws, "_search_batches", scan)
    status, found = await alice.api("GET", "/sessions/search?q=match")
    assert status == 200 and found == before[1:-1]


async def test_browse_limits_scans_and_rechecks_login(site, monkeypatch):
    s = await site([conftest.text_response("private")])
    _, alice, _ = await releases.actors(s)
    await run(alice, "secret")
    ws = s.client.server.app[server._WORKSPACE]
    browse = ws.browse_sessions
    gate = asyncio.Event()
    entered = 0
    active = peak = 0

    async def slow(*args):
        nonlocal entered, active, peak
        entered += 1
        active += 1
        peak = max(peak, active)
        try:
            await gate.wait()
            return await browse(*args)
        finally:
            active -= 1

    monkeypatch.setattr(ws, "browse_sessions", slow)
    async with asyncio.timeout(5):
        pending = [
            asyncio.create_task(alice.api("GET", path))
            for path in ["/sessions", "/sessions/search?q=private"] * 4
        ]
        while entered < 4:
            await asyncio.sleep(0.01)
        assert (await alice.api("POST", "/auth/logout", {}))[0] == 200
        gate.set()
        for status, result in await asyncio.gather(*pending):
            assert status == 401 and "private" not in str(result)
    assert peak == 4
