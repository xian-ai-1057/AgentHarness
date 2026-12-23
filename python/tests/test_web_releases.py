"""以真正 HTTP 帳號、群組、聊天和稽核驗收團隊 Agent。"""

import asyncio
import sqlite3

import pytest

from harness.web import accounts
from harness.web import audit
from harness.web import releases
from tests import conftest
from tests import test_web_accounts
from tests.test_web_accounts import password_of
from tests.test_web_accounts import user_id
from tests.test_web_user_agents import LAWYER
from tests.test_web_user_agents import tool_names

site = test_web_accounts.site
fast_hash = test_web_accounts.fast_hash


async def actors(s):
    return [
        await s.login(name, password_of(name))
        for name in ("boss", "alice", "bob")
    ]


async def submit(person, draft):
    return (
        await person.api(
            "POST",
            f"/agents/{draft['id']}/submit",
            {"updatedAt": draft["updatedAt"]},
        )
    )[0]


async def queue(boss):
    status, info = await boss.api("GET", "/admin/releases")
    assert status == 200
    return info["releases"]


async def decide(person, item, action, group=None):
    return (
        await person.api(
            "POST",
            "/admin/releases/" + item["id"],
            {"revision": item["revision"], "action": action, "groupId": group},
        )
    )[0]


async def visible(person):
    _, project = await person.api("GET", "/project")
    return [a for a in project["agents"] if a.get("team")]


async def test_frozen_snapshot_member_scope_and_tools(site):
    s = await site(script=[conftest.text_response("ok")])
    boss, alice, bob = await actors(s)
    _, group = await boss.api(
        "POST",
        "/admin/groups",
        {"name": "測試組", "members": [user_id(s.root, "bob")]},
    )
    _, draft = await alice.api("POST", "/agents", LAWYER)
    assert await submit(bob, draft) == 404
    assert await submit(alice, draft) == 201
    assert await submit(alice, draft) == 409
    assert (await bob.api("GET", "/admin/releases"))[0] == 403
    [v1] = await queue(boss)
    assert not await visible(bob)
    assert await decide(alice, v1, "approve", "everyone") == 403
    assert await decide(boss, v1, "approve", "missing") == 400
    await alice.api(
        "PATCH", "/agents/" + draft["id"], {"instructions": "未核准的話"}
    )
    assert await submit(alice, draft) == 409
    assert await decide(boss, v1, "approve", group["id"]) == 200
    assert await decide(boss, v1, "approve", "everyone") == 409
    assert not await visible(alice)
    [team] = await visible(bob)
    assert "instructions" not in team and "custom" not in team
    payload = {"agent": team["name"], "text": "問"}
    assert (await alice.api("POST", "/sessions", payload))[0] == 404
    await boss.api("PATCH", "/admin/groups/everyone", {"toolsets": []})
    for options in ({"skills": ["xlsx"]}, {"knowledge": ["default"]}):
        assert (
            await bob.api("POST", "/sessions", {**payload, "options": options})
        )[0] == 400
    status, chat = await bob.api("POST", "/sessions", payload)
    assert status == 201
    await bob.wait_idle(chat["id"])
    request = s.model.requests[0]
    system = request["messages"][0]["content"]
    assert LAWYER["instructions"] in system and "未核准" not in system
    assert "read_file" not in tool_names(request)
    await boss.api("PATCH", "/admin/groups/" + group["id"], {"members": []})
    assert not await visible(bob)
    path = "/sessions/" + chat["id"]
    assert (await bob.api("POST", path + "/messages", {"text": "再問"}))[
        0
    ] == 403
    assert (await bob.api("GET", path))[0] == 200
    await boss.api("DELETE", "/admin/groups/" + group["id"])
    assert (await bob.api("POST", "/sessions", payload))[0] == 404
    assert len(s.model.requests) == 1
    _, data = await boss.api("GET", "/admin/audit?category=agent")
    assert [x["action"] for x in data["entries"]] == [
        "agent.approve",
        "agent.update",
        "agent.submit",
        "agent.create",
    ]
    assert "instructions" not in str(data)
    assert data["entries"][0]["detail"]["groupId"] == group["id"]


async def test_two_reviewers_replace_retire_restore_without_broadening(site):
    s = await site(
        users=(("boss", "admin"), ("alice", "member"), ("bob", "admin"))
    )
    boss, alice, bob = await actors(s)
    _, group = await boss.api(
        "POST",
        "/admin/groups",
        {"name": "小組", "members": [user_id(s.root, "alice")]},
    )
    _, draft = await alice.api("POST", "/agents", LAWYER)
    await submit(alice, draft)
    [v1] = await queue(boss)
    results = await asyncio.gather(
        decide(boss, v1, "approve", group["id"]),
        decide(bob, v1, "approve", group["id"]),
    )
    assert sorted(results) == [200, 409]
    [first] = await visible(alice)
    _, draft = await alice.api(
        "PATCH", "/agents/" + draft["id"], {"name": "第二版"}
    )
    await submit(alice, draft)
    v2, stale = await queue(boss)
    assert await decide(boss, v2, "approve", "everyone") == 200
    assert await decide(boss, stale, "restore") == 409
    [second] = await visible(alice)
    assert second["name"] != first["name"]
    assert (
        await alice.api(
            "POST", "/sessions", {"agent": first["name"], "text": "問"}
        )
    )[0] == 404
    v2, v1 = await queue(boss)
    assert await decide(boss, v1, "restore", "everyone") == 200
    assert await visible(alice) == [first] and not await visible(bob)
    v2, v1 = await queue(boss)
    assert await decide(boss, v1, "retire") == 200
    assert not await visible(alice)
    await boss.api("DELETE", "/admin/groups/" + group["id"])
    assert await decide(boss, (await queue(boss))[1], "restore") == 400
    await submit(alice, draft)
    assert await decide(boss, (await queue(boss))[0], "reject") == 200
    assert await decide(boss, (await queue(boss))[0], "restore") == 409


async def test_no_self_review_or_personal_knowledge(site):
    s = await site()
    boss, alice, _ = await actors(s)
    _, base = await alice.api("POST", "/my/knowledge", {"name": "私有筆記"})
    _, personal = await alice.api(
        "POST", "/agents", {**LAWYER, "knowledgeBases": [base["id"]]}
    )
    assert await submit(alice, personal) == 400
    assert not await queue(boss)
    _, draft = await boss.api("POST", "/agents", LAWYER)
    assert await submit(boss, draft) == 201
    [item] = await queue(boss)
    assert await decide(boss, item, "approve", "everyone") == 403
    assert not await visible(alice)


def test_audit_failure_rolls_back(tmp_path, monkeypatch):
    from harness.web import releases
    from harness.web import user_agents

    log = audit.AuditLog.for_project(tmp_path)
    store = releases.ReleaseStore(log)
    item = user_agents.UserAgent("a", "alice", "測試")

    def failed(*args, **kwargs):
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(log, "record_in", failed)
    with pytest.raises(sqlite3.OperationalError):
        store.submit(accounts.LOCAL_USER, item, "", {})
    assert not store.history({})


@pytest.mark.parametrize("operation", ["retire", "remove"])
async def test_stop_pending_tool_on_revocation(site, operation):
    s = await site([conftest.tool_response(test_web_accounts.WRITE)])
    boss, alice, bob = await actors(s)
    _, group = await boss.api(
        "POST",
        "/admin/groups",
        {"name": "群組", "members": [user_id(s.root, "bob")]},
    )
    _, draft = await alice.api("POST", "/agents", LAWYER)
    assert await submit(alice, draft) == 201
    assert (
        await decide(boss, (await queue(boss))[0], "approve", group["id"])
        == 200
    )
    [shared] = await visible(bob)
    await bob.listen()
    _, chat = await bob.api(
        "POST", "/sessions", {"agent": shared["name"], "text": "寫"}
    )
    await bob.wait_for("approval")
    if operation == "remove":
        await boss.api("PATCH", "/admin/groups/" + group["id"], {"members": []})
    else:
        assert await decide(boss, (await queue(boss))[0], "retire") == 200
    detail = await bob.wait_idle(chat["id"])
    assert detail["summary"]["status"] == "stopped"
    assert not (
        test_web_accounts.private(s.root, user_id(s.root, "bob")) / "a.md"
    ).exists()


async def test_no_unreviewed_skills_or_hidden_shell(site):
    from tests.test_web_skills import NOTES

    s = await site(
        script=[conftest.text_response("好")], extra="sandbox: true\n"
    )
    boss, alice, bob = await actors(s)
    for person in (alice, bob):
        assert (await person.api("POST", "/my/skills", NOTES))[0] == 201
    _, draft = await alice.api(
        "POST",
        "/agents",
        {**LAWYER, "skills": [NOTES["name"]], "toolsets": ["shell"]},
    )
    assert await submit(alice, draft) == 400
    _, draft = await alice.api(
        "PATCH", "/agents/" + draft["id"], {"skills": []}
    )
    assert await submit(alice, draft) == 201
    assert (
        await decide(boss, (await queue(boss))[0], "approve", "everyone") == 200
    )
    await boss.api("PATCH", "/admin/groups/everyone", {"toolsets": []})
    [team] = await visible(bob)
    _, chat = await bob.api(
        "POST", "/sessions", {"agent": team["name"], "text": "問"}
    )
    await bob.wait_idle(chat["id"])
    req = s.model.requests[0]
    assert NOTES["name"] not in str(req["messages"])
    assert "run_command" not in tool_names(req)


async def test_changed_catalog_blocks_stale_approval_and_restore(site):
    import dataclasses

    from tests.test_web_mcp_admin import workspace_of

    s = await site()
    boss, alice, _ = await actors(s)
    _, draft = await alice.api("POST", "/agents", LAWYER)
    assert await submit(alice, draft) == 201
    [v1] = await queue(boss)
    sets = workspace_of(s).project.toolsets
    first, *others = sets["files"]
    sets["files"] = [*others, dataclasses.replace(first, name="extra")]
    [changed] = await queue(boss)
    [review] = changed["toolReview"]
    assert review["source"] == "toolset:files"
    assert first.name in review["submitted"]
    assert review["added"] == ["extra"]
    assert review["unavailable"] == [first.name]
    assert await decide(boss, v1, "approve", "everyone") == 409
    assert await decide(boss, v1, "reject") == 200
    assert await submit(alice, draft) == 201
    v2 = (await queue(boss))[0]
    assert await decide(boss, v2, "approve", "everyone") == 200
    [team] = await visible(alice)
    assert "extra" in team["tools"]
    assert await decide(boss, (await queue(boss))[0], "retire") == 200
    sets["files"] = [first, *others]
    assert await decide(boss, (await queue(boss))[0], "restore") == 409
    assert not await visible(alice)


async def test_tool_manifest_upgrade_does_not_grant_current_catalog(site):
    from harness.web import releases

    s = await site()
    boss, alice, _ = await actors(s)
    _, draft = await alice.api("POST", "/agents", LAWYER)
    assert await submit(alice, draft) == 201
    assert (
        await decide(boss, (await queue(boss))[0], "approve", "everyone") == 200
    )
    log = audit.AuditLog.for_project(s.root)
    with sqlite3.connect(log.path) as db:
        db.execute("ALTER TABLE agent_releases DROP COLUMN tool_manifest")
    db.close()
    releases.ReleaseStore(log)
    [team] = await visible(alice)
    assert not team["tools"]
    [v1] = await queue(boss)
    assert v1["toolReview"] is None
    assert await decide(boss, v1, "retire") == 200
    assert await decide(boss, (await queue(boss))[0], "restore") == 409
    assert await submit(alice, draft) == 201
    assert (
        await decide(boss, (await queue(boss))[0], "approve", "everyone") == 200
    )
    [team] = await visible(alice)
    assert "read_file" in team["tools"]


async def test_skill_only_exposes_approved_tools_after_load(site):
    import dataclasses

    from harness import skills
    from tests.test_web_mcp_admin import workspace_of

    s = await site(
        [
            conftest.tool_response(("load_skill", {"name": "helper"})),
            conftest.text_response("ok"),
        ]
    )
    boss, alice, bob = await actors(s)
    project = workspace_of(s).project
    base = project.toolsets["files"][0]
    original = dataclasses.replace(base, name="original")
    changed = dataclasses.replace(base, name="changed")
    helper = skills.Skill(
        "helper", "幫手", "使用說明", tools=[original, changed]
    )
    project.skills["helper"] = helper
    _, draft = await alice.api(
        "POST", "/agents", {"name": "測試技能", "skills": ["helper"]}
    )
    assert await submit(alice, draft) == 201
    assert (
        await decide(boss, (await queue(boss))[0], "approve", "everyone") == 200
    )
    helper.tools[:] = [
        original,
        dataclasses.replace(changed, parameters={}),
        dataclasses.replace(base, name="new_tool"),
    ]
    [team] = await visible(bob)
    _, chat = await bob.api(
        "POST", "/sessions", {"agent": team["name"], "text": "問"}
    )
    await bob.wait_idle(chat["id"])
    first, second = map(tool_names, s.model.requests)
    assert "original" not in first and "original" in second
    assert "changed" not in second and "new_tool" not in second


def test_remote_contract_covers_destination_but_not_operating_limits():
    from harness import tools
    from harness.web import external_agents
    from harness.web import releases

    endpoint = external_agents.Endpoint(
        url="https://example.org/mcp",
        tool="ask",
        description="遠端",
        maxLevel="internal",
        resultLevel="internal",
    )
    target = tools.Tool("ask", "遠端", {}, str)

    def digest(**changes):
        remote = external_agents.Remote(
            "remote", endpoint.model_copy(update=changes), target
        )
        return releases.fingerprint(remote.tool())

    assert digest() == digest(timeoutSeconds=5, maxConcurrent=1)
    assert digest() != digest(url="https://example.org/other")
    assert digest() != digest(tool="other")
    assert digest() != digest(maxLevel="public")
    assert releases.fingerprint(target, endpoint.url) != releases.fingerprint(
        target, "https://example.org/other"
    )


async def test_review_pages_keep_current_revision_and_publication(site):
    s = await site()
    boss, alice, _ = await actors(s)
    _, draft = await alice.api("POST", "/agents", LAWYER)
    path = "/admin/releases"
    for v in range(1, 6):
        assert await submit(alice, draft) == 201
        row = (await queue(boss))[0]
        action = "approve" if v <= 2 else "reject"
        assert await decide(boss, row, action, "everyone") == 200
    assert await submit(alice, draft) == 201
    _, pending = await boss.api("GET", path + "?view=pending")
    [v6] = pending["releases"]
    assert v6["version"] == 6 and v6["activeVersion"] == 2
    assert pending["nextBefore"] is None
    _, published = await boss.api("GET", path + "?view=published")
    [active] = published["releases"]
    assert active["version"] == 2
    assert active["publication"] != active["revision"] == v6["revision"]
    _, page = await boss.api("GET", path + "?view=history&limit=2")
    assert [r["version"] for r in page["releases"]] == [5, 4]
    cursor = page["nextBefore"]
    assert cursor == page["releases"][-1]["id"]
    assert await decide(boss, v6, "reject") == 200
    _, older = await boss.api(
        "GET", path + "?view=history&limit=2&before=" + cursor
    )
    assert [r["version"] for r in older["releases"]] == [3, 1]
    assert older["nextBefore"] is None
    retired = older["releases"][-1]
    assert (
        retired["activeVersion"] == 2 and retired["revision"] > v6["revision"]
    )
    assert await decide(boss, retired, "restore") == 200
    for invalid in (
        "limit=0",
        "limit=51",
        "limit=x",
        "view=bad",
        "before=xyz",
        "view=apps&limit=5",
        "limit=2&limit=3",
    ):
        assert (await boss.api("GET", path + "?" + invalid))[0] == 400
    assert (await alice.api("GET", path + "?view=apps"))[0] == 403


async def test_agent_menu_config_reads_do_not_grow_per_agent(site, monkeypatch):
    from harness.web import workspace

    s = await site()
    boss, alice, bob = await actors(s)
    original = workspace.config_lib.read_config
    reads = 0

    def count(*args, **kwargs):
        nonlocal reads
        reads += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(workspace.config_lib, "read_config", count)

    async def menu(person):
        nonlocal reads
        reads = 0
        status, project = await person.api("GET", "/project")
        assert status == 200
        return reads, project["agents"]

    base, _ = await menu(bob)
    for i in range(5):
        _, draft = await alice.api(
            "POST", "/agents", {**LAWYER, "name": f"測試助理{i}"}
        )
        assert await submit(alice, draft) == 201
        assert (
            await decide(boss, (await queue(boss))[0], "approve", "everyone")
            == 200
        )
    for person, expected in [(bob, 5), (alice, 10)]:
        count_after, agents = await menu(person)
        entries = [a for a in agents if a.get("team") or a.get("custom")]
        assert len(entries) == expected
        assert all(
            a["description"] == LAWYER["description"]
            and "read_file" in a["tools"]
            for a in entries
        )
        assert all("instructions" not in a for a in entries)
        assert count_after == base
    await boss.api("PATCH", "/admin/groups/everyone", {"toolsets": []})
    assert all(not a["tools"] for a in await visible(bob))


async def test_team_directory_project_pages_search_and_revocation(site):
    s = await site(script=[conftest.text_response("ok")])
    boss, alice, bob = await actors(s)
    _, group = await boss.api(
        "POST",
        "/admin/groups",
        {"name": "內部", "members": [user_id(s.root, "bob")]},
    )
    for i in range(5):
        _, draft = await alice.api(
            "POST", "/agents", {**LAWYER, "name": f"貸款_{i}"}
        )
        assert await submit(alice, draft) == 201
        assert (
            await decide(
                boss,
                (await queue(boss))[0],
                "approve",
                group["id"] if i in (0, 3) else "everyone",
            )
            == 200
        )
    # 即使送審時間相同，也要穩定翻頁。
    with sqlite3.connect(s.root / accounts.DB_FILE) as db:
        db.execute("UPDATE agent_releases SET submitted=100")
    db.close()
    whole = await visible(bob)
    assert len(whole) == 5 and whole[-1]["label"] == "貸款_0 · v1"
    _, project = await bob.api("GET", "/project?teamLimit=2")
    assert [a for a in project["agents"] if a.get("team")] == whole[:2]
    assert any(not a.get("team") for a in project["agents"])
    _, author = await alice.api("GET", "/project?teamLimit=1")
    assert len([a for a in author["agents"] if a.get("custom")]) == 5
    cursor = project["teamNextBefore"]
    path = "/team-agents?"
    items = whole[:2]
    while cursor:
        status, page = await bob.api("GET", path + "limit=2&before=" + cursor)
        assert status == 200 and len(items) < 5
        items += page["agents"]
        cursor = page["nextBefore"]
    assert items == whole
    target = whole[-1]["name"]
    for query in ("q=貸款_0", "name=" + target):
        _, found = await bob.api("GET", path + query)
        assert found == {"agents": [whole[-1]], "nextBefore": None}
        for other in (alice, boss):
            _, hidden = await other.api("GET", path + query)
            assert hidden == {"agents": [], "nextBefore": None}
    _, hidden = await bob.api("GET", path + "q=合約條款")
    assert hidden["agents"] == []
    status, chat = await bob.api(
        "POST", "/sessions", {"agent": target, "text": "問"}
    )
    assert status == 201
    await bob.wait_idle(chat["id"])
    assert (
        LAWYER["instructions"] in s.model.requests[0]["messages"][0]["content"]
    )
    # 查詢游標指向的發布已下架，後一頁仍可讀。
    assert await decide(boss, (await queue(boss))[1], "retire") == 200
    _, older = await bob.api(
        "GET", path + "limit=2&before=" + project["teamNextBefore"]
    )
    assert older["agents"] == whole[2:4]
    assert (
        await boss.api("PATCH", "/admin/groups/" + group["id"], {"members": []})
    )[0] == 200
    session = "/sessions/" + chat["id"]
    assert (await bob.api("GET", session))[0] == 200
    assert (await bob.api("POST", session + "/messages", {"text": "問"}))[
        0
    ] == 403
    assert len(s.model.requests) == 1
    _, missing = await bob.api("GET", path + "name=" + target)
    assert missing["agents"] == []
    assert (
        await bob.api("POST", "/sessions", {"agent": target, "text": "問"})
    )[0] == 404
    for bad in (
        "limit=0",
        "limit=51",
        "before=abc",
        "name=main",
        "q=a&q=b",
        "name=" + target + "&q=貸款",
        "name=" + target + "&name=" + target,
        "q=" + "x" * 81,
    ):
        assert (await bob.api("GET", path + bad))[0] == 400
    for bad in (
        "teamLimit=51",
        "teamLimit=-1",
        "teamLimit=bad",
        "teamLimit=1&teamLimit=2",
        "teamLimit=",
    ):
        assert (await bob.api("GET", "/project?" + bad))[0] == 400


async def test_team_directory_replaces_old_menu_index(site):
    s = await site()
    boss, alice, bob = await actors(s)
    _, draft = await alice.api("POST", "/agents", LAWYER)
    assert await submit(alice, draft) == 201
    assert (
        await decide(boss, (await queue(boss))[0], "approve", "everyone") == 200
    )
    before = await visible(bob)
    # 已補齊 agent_name 但仍使用舊選單索引的資料庫。
    with sqlite3.connect(s.root / accounts.DB_FILE) as db:
        db.execute("DROP INDEX IF EXISTS releases_directory")
        db.execute(
            "CREATE INDEX IF NOT EXISTS releases_menu "
            "ON agent_releases(status, submitted DESC)"
        )
    db.close()
    for _ in range(2):
        releases.ReleaseStore(audit.AuditLog.for_project(s.root))
        with sqlite3.connect(s.root / accounts.DB_FILE) as db:
            names = {
                r[1] for r in db.execute("PRAGMA index_list(agent_releases)")
            }
            assert "releases_menu" not in names
            assert [
                r[2]
                for r in db.execute("PRAGMA index_info(releases_directory)")
            ] == ["status", "submitted", "group_id", "agent_name"]
        db.close()
        status, page = await bob.api("GET", "/team-agents?q=" + LAWYER["name"])
        assert status == 200 and page["agents"] == before and len(before) == 1
