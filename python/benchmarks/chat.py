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


async def run(root, users, requests, expected):
    (root / "agents").mkdir()
    (root / "harness.yaml").write_text("name: load\ndefaultAgent: main\n")
    (root / "agents/main.md").write_text(
        "---\nname: main\nmodel: synthetic\ntools: []\n---\nEcho."
    )
    release = asyncio.Event()
    entered = 0
    active = peak = 0

    async def model(model, messages, tools, params):
        nonlocal entered, active, peak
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
            streams = await asyncio.gather(
                *(
                    http.get(site.make_url("/api/events"), headers=h)
                    for h in headers
                )
            )
            for stream in streams:
                stream.raise_for_status()
                assert b"hello" in await stream.content.readuntil(b"\n\n")
            # 先分批建立每個請求的獨立連線，避免作業系統的 TCP backlog
            # 干擾應用層測量。計時涵蓋同時送出的所有 POST，不含登入。
            senders = [
                await stack.enter_async_context(
                    aiohttp.ClientSession(headers=headers[i % users])
                )
                for i in range(requests)
            ]

            async def warm(client):
                async with client.get(site.make_url("/api/auth/me")) as reply:
                    reply.raise_for_status()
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
                    site.make_url("/api/sessions"),
                    json={"text": text},
                ) as response:
                    body = await response.json()
                    latency.append(time.perf_counter() - started)
                    statuses[response.status] += 1
                    if response.status == 201:
                        accepted[body["id"]] = (owner, text)
                    elif response.status not in (429, 503):
                        raise RuntimeError((response.status, body))

            await asyncio.gather(*(send(i) for i in range(requests)))
            if expected is not None and len(accepted) != expected:
                raise RuntimeError(f"預期受理 {expected}，實際 {statuses}")
            assert len(accepted) == statuses[201]
            while entered < len(accepted):
                await asyncio.sleep(0.01)
            assert entered == len(accepted) and active == entered and active > 0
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

            released = time.perf_counter()
            release.set()
            await asyncio.gather(
                *(receive(i, s) for i, s in enumerate(streams))
            )
            assert finished.keys() == accepted.keys()
            print(
                json.dumps(
                    dict(
                        users=users,
                        requests=requests,
                        status=dict(statuses),
                        peak=peak,
                        completed=len(finished),
                        admissionP95Ms=p95(latency),
                        afterReleaseFirstP95Ms=p95(first.values()),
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
    args = parser.parse_args()
    if not 1 <= args.users <= args.requests:
        parser.error("需要 1 <= users <= requests")
    with tempfile.TemporaryDirectory() as temp:
        asyncio.run(
            run(Path(temp), args.users, args.requests, args.expect_accepted)
        )
