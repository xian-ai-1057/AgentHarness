"""使用暫存專案、真實 HTTP/SSE 和可控制回覆時機的假模型測試多人對話。"""

import argparse
import asyncio
import contextlib
import json
import math
import secrets
import tempfile
import time
from collections import Counter
from pathlib import Path

import aiohttp
from aiohttp.test_utils import TestServer

from harness import datatypes
from harness import project
from harness.web import accounts
from harness.web import server


def p95(values):
    return round(1000 * sorted(values)[math.ceil(len(values) * 0.95) - 1], 1)


async def publish(site, http, store, author, *, app=False):
    """用真實 HTTP 路由建立、送審與發布，準備時間不列入受理延遲。"""
    admin = store.find_user("admin")
    reviewer = {"Cookie": f"{server.COOKIE}={store.create_login(admin.id)}"}

    async def call(headers, path, data=None):
        async with http.request(
            "GET" if data is None else "POST",
            site.make_url("/api/" + path),
            headers=headers,
            json=data,
        ) as response:
            response.raise_for_status()
            return await response.json()

    draft = await call(
        author,
        "agents",
        {"name": "團隊測試", "instructions": "Team benchmark marker"},
    )
    await call(
        author,
        f"agents/{draft['id']}/submit",
        {"updatedAt": draft["updatedAt"]},
    )
    [item] = (await call(reviewer, "admin/releases"))["releases"]
    await call(
        reviewer,
        f"admin/releases/{item['id']}",
        {
            "revision": item["revision"],
            "action": "approve",
            "groupId": "everyone",
        },
    )
    if app:
        [published] = (await call(reviewer, "admin/releases"))["releases"]
        issued = await call(
            reviewer,
            "admin/apps",
            {
                "name": "benchmark",
                "days": 1,
                "releaseId": item["id"],
                "revision": published["publication"],
            },
        )
        return {"Authorization": "Bearer " + issued["token"]}
    [team] = [
        a for a in (await call(author, "project"))["agents"] if a.get("team")
    ]
    return team["name"]


async def run(
    root, users, requests, expected, team=False, service=False, classified=False
):
    (root / "agents").mkdir()
    config = "name: load\ndefaultAgent: main\n"
    if classified:
        config += """
dataClassification:
  inputLevel: confidential
  defaultClearance: internal
  models:
    synthetic-local: confidential
  routeTo: synthetic-local
"""
    (root / "harness.yaml").write_text(config)
    (root / "agents/main.md").write_text(
        "---\nname: main\nmodel: synthetic\ntools: []\n---\nEcho."
    )
    release = asyncio.Event()
    models = Counter()
    entered = 0
    active = peak = 0

    async def model(model, messages, tools, params):
        nonlocal entered, active, peak
        if team or service:
            assert "Team benchmark marker" in messages[0]["content"]
        models[model] += 1
        entered += 1
        active += 1
        peak = max(peak, active)
        try:
            await release.wait()
            text = messages[-1]["content"]
            for part in text:
                yield part
                await asyncio.sleep(0)
            yield datatypes.ModelResponse(
                message={"role": "assistant", "content": text},
                tool_calls=[],
                usage=datatypes.Usage(),
                finish_reason="stop",
            )
        finally:
            active -= 1

    loaded = project.load_project(root)
    app = server.create_app(
        loaded, password=secrets.token_urlsafe(), model_fn=model
    )
    store = accounts.AccountStore.for_project(root)
    headers = []
    for i in range(users):
        member, _ = store.create_user(f"user{i}")
        token = store.create_login(member.id)
        headers.append({"Cookie": f"{server.COOKIE}={token}"})

    try:
        async with (
            TestServer(app) as site,
            contextlib.AsyncExitStack() as stack,
            aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(limit=0)
            ) as http,
            asyncio.timeout(90),
        ):
            agent = (
                await publish(site, http, store, headers[0], app=service)
                if team or service
                else None
            )
            streams = await asyncio.gather(
                *(
                    http.get(site.make_url("/api/events"), headers=h)
                    for h in headers
                    if not service
                )
            )
            for stream in streams:
                stream.raise_for_status()
                assert b"hello" in await stream.content.readuntil(b"\n\n")
            # 先分批建立每個請求的獨立連線，避免作業系統的 TCP backlog
            # 干擾應用層測量。計時涵蓋同時送出的所有 POST，不含登入。
            senders = [
                await stack.enter_async_context(
                    aiohttp.ClientSession(
                        headers=agent if service else headers[i % users]
                    )
                )
                for i in range(requests)
            ]

            async def warm(client):
                path = "/api/v1/runs/" + "0" * 32 if service else "/api/auth/me"
                async with client.get(site.make_url(path)) as reply:
                    assert reply.status == (404 if service else 200)
                    await reply.read()

            for i in range(0, requests, 50):
                await asyncio.gather(*(warm(c) for c in senders[i : i + 50]))
            server._warm_up()
            accepted = {}
            statuses = Counter()
            latency = []
            started = time.perf_counter()

            async def send(i):
                owner = i % users
                text = f"request-{i:05}"
                async with senders[i].post(
                    site.make_url(
                        "/api/v1/runs" if service else "/api/sessions"
                    ),
                    headers={"Idempotency-Key": text} if service else {},
                    json={"text": text, **({"agent": agent} if team else {})},
                ) as response:
                    body = await response.json()
                    latency.append(time.perf_counter() - started)
                    statuses[response.status] += 1
                    if response.status == (202 if service else 201):
                        if team:
                            assert body["agent"] == agent
                        accepted[body["id"]] = (owner, text)
                    elif response.status not in (429, 503):
                        raise RuntimeError((response.status, body))

            await asyncio.gather(*(send(i) for i in range(requests)))
            if expected is not None and len(accepted) != expected:
                raise RuntimeError(f"預期受理 {expected}，實際 {statuses}")
            assert len(accepted) == statuses[202 if service else 201]
            while entered < len(accepted):
                await asyncio.sleep(0.01)
            assert entered == len(accepted) and active == entered and active > 0
            if classified and models != {"synthetic-local": len(accepted)}:
                raise RuntimeError(f"未依輸入等級派送：{models}")
            finished = {}
            first = {}
            replies = {}
            counts = Counter(owner for owner, _ in accepted.values())

            async def receive(owner, stream):
                remaining = counts[owner]
                while remaining:
                    line = await stream.content.readline()
                    if not line:
                        raise RuntimeError("SSE closed")
                    if not line.startswith(b"data: "):
                        continue
                    event = json.loads(line[6:])
                    sid = event.get("sessionId") or event.get(
                        "summary", {}
                    ).get("id")
                    if sid is None:
                        continue
                    expected_owner, text = accepted[sid]
                    assert expected_owner == owner
                    if event["type"] == "text_delta":
                        first.setdefault(sid, time.perf_counter() - released)
                        replies[sid] = replies.get(sid, "") + event["text"]
                    if event["type"] == "run_end":
                        assert replies[sid] == text and sid not in finished
                        finished[sid] = time.perf_counter() - released
                        remaining -= 1

            async def poll(client, sid, text):
                while True:
                    async with client.get(
                        site.make_url("/api/v1/runs/" + sid)
                    ) as reply:
                        reply.raise_for_status()
                        body = await reply.json()
                    if body["status"] != "running":
                        assert body == {
                            "status": "done",
                            "id": sid,
                            "output": text,
                        }
                        finished[sid] = time.perf_counter() - released
                        return
                    await asyncio.sleep(0.05)

            released = time.perf_counter()
            release.set()
            if service:
                await asyncio.gather(
                    *(
                        poll(c, sid, text)
                        for c, (sid, (_, text)) in zip(
                            senders, accepted.items(), strict=False
                        )
                    )
                )
            else:
                await asyncio.gather(
                    *(receive(i, s) for i, s in enumerate(streams))
                )
            assert finished.keys() == accepted.keys()
            print(
                json.dumps(
                    dict(
                        agent="service"
                        if service
                        else "team"
                        if team
                        else "main",
                        users=users,
                        requests=requests,
                        status=dict(statuses),
                        peak=peak,
                        classified=classified,
                        models=dict(models),
                        completed=len(finished),
                        admissionP95Ms=p95(latency),
                        batchToFirstP95Ms=p95(
                            [released - started + t for t in first.values()]
                        )
                        if first
                        else None,
                        batchToEndP95Ms=p95(
                            [released - started + t for t in finished.values()]
                        ),
                        afterReleaseFirstP95Ms=p95(first.values())
                        if first
                        else None,
                        afterReleaseEndP95Ms=p95(finished.values()),
                    ),
                    sort_keys=True,
                )
            )
            for stream in streams:
                stream.close()
    finally:
        loaded.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--users", type=int, default=100)
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--expect-accepted", type=int)
    parser.add_argument(
        "--classified",
        action="store_true",
        help="設定輸入最低等級並驗證每次呼叫都改送核可模型",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--service",
        action="store_true",
        help="單一應用呼叫團隊 Agent，透過 GET 取得結果",
    )
    mode.add_argument(
        "--team", action="store_true", help="以審核發布的團隊 Agent 測量"
    )
    args = parser.parse_args()
    if args.service:
        args.users = 1
    if not 1 <= args.users <= args.requests:
        parser.error("需要 1 <= users <= requests")
    with tempfile.TemporaryDirectory() as temp:
        asyncio.run(
            run(
                Path(temp),
                args.users,
                args.requests,
                args.expect_accepted,
                args.team,
                args.service,
                args.classified,
            )
        )
