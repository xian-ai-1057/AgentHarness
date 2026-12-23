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
    root,
    users,
    requests,
    expected,
    team=False,
    service=False,
    classified=False,
    expected_peak=None,
    delay_ms=0,
    rounds=1,
    drain=False,
    rotate=False,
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
    calls = Counter()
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
            if delay_ms:
                await asyncio.sleep(delay_ms / 1000)
            text = messages[-1]["content"]
            calls[text] += 1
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
            asyncio.timeout(90 * rounds),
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
            prior = {}

            if drain or rotate:
                admin = store.find_user("admin")
                login = store.create_login(admin.id)
                reviewer = {"Cookie": f"{server.COOKIE}={login}"}

            async def rotate_and_replay(accepted):
                async with http.get(
                    site.make_url("/api/admin/apps"), headers=reviewer
                ) as reply:
                    reply.raise_for_status()
                    [app_info] = (await reply.json())["apps"]
                url = site.make_url(f"/api/admin/apps/{app_info['id']}/rotate")
                async with http.post(
                    url,
                    headers=reviewer,
                    json={"keyVersion": app_info["keyVersion"]},
                ) as reply:
                    reply.raise_for_status()
                    updated = await reply.json()
                assert updated["id"] == app_info["id"]
                runs = site.make_url("/api/v1/runs")
                async with senders[0].get(runs / next(iter(accepted))) as reply:
                    assert reply.status == 401
                for client in senders:
                    client.headers["Authorization"] = (
                        "Bearer " + updated["token"]
                    )

                async def replay(client, sid, text):
                    async with client.post(
                        runs,
                        headers={"Idempotency-Key": text},
                        json={"text": text},
                    ) as reply:
                        assert reply.status == 200
                        body = await reply.json()
                        assert body["id"] == sid and body["status"] == "running"

                await asyncio.gather(
                    *(
                        replay(c, sid, text)
                        for c, (sid, (_, text)) in zip(
                            senders, accepted.items(), strict=False
                        )
                    )
                )

            async def set_draining(enabled, active_count, waiting_count):
                url = site.make_url("/api/admin/capacity")
                async with http.get(url, headers=reviewer) as reply:
                    reply.raise_for_status()
                    current = await reply.json()
                assert current["draining"] is not enabled
                assert current["active"] == active_count
                assert current.get("queued", 0) == waiting_count
                async with http.put(
                    url,
                    headers=reviewer,
                    json={"draining": enabled, "revision": current["revision"]},
                ) as reply:
                    reply.raise_for_status()
                    assert (await reply.json())["draining"] is enabled

            async def probe():
                path = "/api/v1/runs" if service else "/api/sessions"
                key = secrets.token_hex(12)
                async with senders[0].post(
                    site.make_url(path),
                    headers={"Idempotency-Key": key} if service else {},
                    json={"text": "maintenance"},
                ) as reply:
                    assert reply.status == 503
                    assert "暫停" in (await reply.json())["error"]

            async def burst(index):
                nonlocal entered, peak
                assert active == 0
                entered = peak = 0
                calls.clear()
                models.clear()
                release.clear()
                accepted = {}
                statuses = Counter()
                latency = []
                started = time.perf_counter()

                async def send(i):
                    owner = i % users
                    text = f"request-{index}-{i:05}"
                    async with senders[i].post(
                        site.make_url(
                            "/api/v1/runs" if service else "/api/sessions"
                        ),
                        headers={"Idempotency-Key": text} if service else {},
                        json={
                            "text": text,
                            **({"agent": agent} if team else {}),
                        },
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
                capacity = app[server._WORKSPACE].capacity
                queued = capacity.snapshot().get("queued", 0)
                # 首批進入模型後放行，不能等排隊者也進入才放行。
                target = len(accepted) - queued
                if expected_peak is not None and target != expected_peak:
                    raise RuntimeError(
                        f"首批預期 {expected_peak}，實際 {target}"
                    )
                while entered < target:
                    if capacity.active < target or capacity.timeouts:
                        raise RuntimeError(f"首批未完成：{capacity.snapshot()}")
                    await asyncio.sleep(0.01)
                assert entered == target and active == entered and active > 0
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
                        if sid not in accepted and event["type"] == "session":
                            # 前一批結束後的最後一次摘要，連線仍由同一個人持有。
                            assert prior.get(sid) == owner
                            continue
                        expected_owner, text = accepted[sid]
                        assert expected_owner == owner
                        if event["type"] in ("run_error", "run_stopped"):
                            raise RuntimeError(
                                f"未完成 {sid}：{capacity.snapshot()}"
                            )
                        if event["type"] == "text_delta":
                            first.setdefault(
                                sid, time.perf_counter() - released
                            )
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

                if drain:
                    await set_draining(True, active, queued)
                    await probe()
                if rotate:
                    await rotate_and_replay(accepted)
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
                await asyncio.sleep(0)
                assert capacity.active == 0 and not capacity.slow_streams
                if drain:
                    await probe()
                    await set_draining(False, 0, 0)
                    assert capacity.rejected_draining == 2 * index
                prior.clear()
                prior.update(
                    {sid: owner for sid, (owner, _) in accepted.items()}
                )
                assert entered == len(accepted) and peak <= capacity.total
                assert calls == Counter(text for _, text in accepted.values())
                assert not capacity.timeouts and not capacity.snapshot().get(
                    "queued"
                )
                if expected_peak is not None and capacity.peak != expected_peak:
                    raise RuntimeError(f"超過預期尖峰：{capacity.snapshot()}")
                if classified and models != {"synthetic-local": len(accepted)}:
                    raise RuntimeError(f"未依輸入等級派送：{models}")
                print(
                    json.dumps(
                        dict(
                            agent="service"
                            if service
                            else "team"
                            if team
                            else "main",
                            batch=index,
                            users=users,
                            requests=requests,
                            status=dict(statuses),
                            peak=peak,
                            queued=queued,
                            delayMs=delay_ms,
                            maintenanceProbes=2 if drain else 0,
                            rotationReplays=len(accepted) if rotate else 0,
                            peakRuns=capacity.peak,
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
                                [
                                    released - started + t
                                    for t in finished.values()
                                ]
                            ),
                            afterReleaseFirstP95Ms=p95(first.values())
                            if first
                            else None,
                            afterReleaseEndP95Ms=p95(finished.values()),
                        ),
                        sort_keys=True,
                    )
                )

            for index in range(1, rounds + 1):
                await burst(index)
            for stream in streams:
                stream.close()
    finally:
        loaded.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--users", type=int, default=100)
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--expect-accepted", type=int)
    parser.add_argument("--expect-peak", type=int)
    parser.add_argument(
        "--rounds", type=int, default=1, help="同一程序及連線重複的批次數"
    )
    parser.add_argument(
        "--delay-ms", type=int, default=0, help="每次合成推論額外等待的毫秒數"
    )
    parser.add_argument(
        "--classified",
        action="store_true",
        help="設定輸入最低等級並驗證每次呼叫都改送核可模型",
    )
    parser.add_argument(
        "--drain",
        action="store_true",
        help="每批受理後暫停新回合，驗證清空再恢復受理",
    )
    parser.add_argument(
        "--rotate",
        action="store_true",
        help="每批受理後換發應用金鑰，驗證舊金鑰失效並以新金鑰重送已受理的請求",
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
    if args.rounds < 1:
        parser.error("批次數必須大於零")
    if args.delay_ms < 0:
        parser.error("延遲不可為負數")
    if args.rotate and not args.service:
        parser.error("--rotate 需搭配 --service")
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
                args.expect_peak,
                args.delay_ms,
                args.rounds,
                args.drain,
                args.rotate,
            )
        )
