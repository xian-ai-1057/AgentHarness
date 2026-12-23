"""從 CLI 經獨立的 Web 程序連到隔離的串流端點。"""

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer


@pytest.mark.parametrize(
    "fault,min_peak,ok",
    [
        (None, 1, True),
        ("730002", 1, False),
        ("730001", 1, False),
        (None, 2, False),
        ("stall", 1, False),
    ],
)
async def test_endpoint_recovery(fault, min_peak, ok):
    seen = []
    model = "test-stream"

    async def models(request):
        return web.json_response({"data": [{"id": model}]})

    async def chat(request):
        body = await request.json()
        code = body["messages"][-1]["content"][-6:]
        seen.append(code)
        if fault == "stall" and code == "730002":
            await asyncio.sleep(2)
        answer = "000000" if code == fault else code
        chunks = []
        for text in (answer[:3], answer[3:], ""):
            choice = dict(
                index=0,
                delta={"content": text},
                finish_reason=None if text else "stop",
            )
            chunk = dict(
                id="c",
                object="chat.completion.chunk",
                model=model,
                choices=[choice],
            )
            chunks.append("data: " + json.dumps(chunk) + "\n\n")
        return web.Response(
            text="".join(chunks) + "data: [DONE]\n\n",
            content_type="text/event-stream",
        )

    app = web.Application()
    app.router.add_get("/v1/models", models)
    app.router.add_post("/v1/chat/completions", chat)
    async with TestServer(app) as site:
        env = dict(
            os.environ,
            HARNESS_API_KEY="test-only",
            HARNESS_MAX_RUNS="1",
            HARNESS_MAX_QUEUED_RUNS="2",
            HARNESS_MAX_QUEUED_PER_OWNER="2",
        )
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "benchmarks/endpoint.py",
            "--run",
            "--port",
            str(site.port),
            "--model",
            model,
            "--min-peak",
            str(min_peak),
            "--recovery-timeout",
            "1" if fault == "stall" else "20",
            cwd=Path(__file__).resolve().parents[1],
            env=env,
            stdout=asyncio.subprocess.PIPE,
        )
        stdout, _ = await proc.communicate()
    assert proc.returncode == (0 if ok else 1)
    report = json.loads(stdout)
    assert report["passed"] is ok
    assert report["capacity"]["peak"] == 1
    assert report["capacity"]["started"] == 2
    assert report["web"]["count"] == report["api"]["count"] == 1
    assert report["api"]["lastMs"] is None
    web_result = report["web"]
    assert (
        web_result["firstMs"]["p95"]
        <= web_result["lastMs"]["p95"]
        <= web_result["endMs"]["p95"]
    )
    assert report["api"]["results"] == {
        "wrong_answer" if fault == "730001" else "correct": 1
    }
    recovery = report["recovery"]
    assert b"test-only" not in stdout
    assert not any(f'"{code}"'.encode() in stdout for code in seen)
    if fault == "stall":
        assert recovery["status"] == "timeout"
        assert recovery["elapsedMs"] >= 990
        assert "730003" not in seen
        return
    assert recovery["status"] == ("failed" if fault == "730002" else "verified")
    assert recovery["probes"]["api"]["status"] == "correct"
    assert recovery["probes"]["web"]["status"] == (
        "wrong_answer" if fault == "730002" else "correct"
    )
    assert 0 <= recovery["idleAfterMs"] <= recovery["elapsedMs"]
    assert sorted(seen) == ["730000", "730001", "730002", "730003"]
