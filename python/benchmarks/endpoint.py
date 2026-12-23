"""本機推論驗收。獨立 Web 程序與暫存團隊，僅使用合成資料。"""

import argparse
import asyncio
import json
import math
import os
import re
import signal
import sys
import tempfile
import time
from collections import Counter
from contextlib import AsyncExitStack
from contextlib import asynccontextmanager
from pathlib import Path

import aiohttp
import yaml
from chat import publish

from harness.web import accounts
from harness.web import server


@asynccontextmanager
async def launch(root, model, port):
    (root / "agents").mkdir()
    (root / "agents/main.md").write_text(
        "---\nname: main\ntools: []\n---\nTest"
    )
    (root / "harness.yaml").write_text(
        yaml.safe_dump(
            dict(
                name="test",
                defaultAgent="main",
                model=model,
                dataClassification=dict(
                    inputLevel="confidential",
                    defaultClearance="internal",
                    models={model: "confidential"},
                ),
            )
        )
    )
    env = {
        k: v
        for k, v in os.environ.items()
        if k
        in ("PATH", "HOME", "HARNESS_API_KEY", "HARNESS_QUEUE_TIMEOUT_SECONDS")
        or k.startswith(("HARNESS_MAX_RUNS", "HARNESS_MAX_QUEUED"))
    }
    env.update(
        HARNESS_BASE_URL=f"http://127.0.0.1:{port}/v1",
        HARNESS_MODEL=model,
        HARNESS_REQUIRE_MODEL_LIST="1",
        LITELLM_LOCAL_MODEL_COST_MAP="True",
        PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"),
    )
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-u",
        "-m",
        "harness",
        "web",
        "-p",
        str(root),
        "--host",
        "127.0.0.1",
        "--port",
        "0",
        env=env,
        cwd=root,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(60):
            while line := await proc.stdout.readline():
                if match := re.search(
                    rb"http://127[.]0[.]0[.]1:[0-9]+$", line.strip()
                ):
                    break
            else:
                raise RuntimeError("測試站未啟動，請確認套件與容量設定")

        # 只解析臨時站台位址。模型輸出、請求內容、金鑰均不寫進報表。
        # 持續排空子程序輸出，避免壓測時卡在管線。
        async def drain():
            while await proc.stdout.read(65536):
                pass

        reader = asyncio.create_task(drain())
        try:
            yield match[0].decode()
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
    finally:
        if proc.returncode is None:
            proc.send_signal(signal.SIGINT)
        try:
            await asyncio.wait_for(proc.communicate(), 10)
        except TimeoutError:
            proc.kill()
            await proc.communicate()


def percentiles(values):
    ordered = sorted(values)
    return (
        {
            f"p{p}": round(
                ordered[math.ceil(p * len(ordered) / 100) - 1] * 1000, 1
            )
            for p in (50, 95, 99)
        }
        if ordered
        else None
    )


async def request(client, stream, agent, index, timeout):
    started = time.perf_counter()
    result = {
        "channel": "web" if stream is not None else "api",
        "status": "timeout",
    }
    code = str(730000 + index)
    body = {"text": f"只回答這六個數字，請勿加說明或標點。{code}"}
    path = "/api/v1/runs"
    headers = {"Idempotency-Key": code}
    if stream is not None:
        body["agent"] = agent
        path = "/api/sessions"
        headers = {}
    try:
        async with asyncio.timeout(timeout):
            async with client.post(
                path, headers=headers, json=body
            ) as response:
                result["http"] = response.status
                if response.status not in (201, 202):
                    result["status"] = "rejected"
                    return result
                data = await response.json()
            result["admission"] = time.perf_counter() - started
            sid = data["id"]
            if stream is not None:
                output = ""
                while line := await stream.content.readline():
                    if not line.startswith(b"data: "):
                        continue
                    event = json.loads(line[6:])
                    kind = event["type"]
                    if kind not in (
                        "text_delta",
                        "run_end",
                        "run_error",
                        "run_stopped",
                    ):
                        continue
                    if event["sessionId"] != sid:
                        result["status"] = "unexpected_session"
                        return result
                    if kind == "text_delta":
                        if event["text"] and "first" not in result:
                            result["first"] = time.perf_counter() - started
                        output += event["text"]
                    elif kind == "run_end":
                        break
                    else:
                        result["status"] = kind
                        return result
                else:
                    result["status"] = "disconnected"
                    return result
            else:
                while data["status"] == "running":
                    async with client.get(
                        "/api/v1/runs/" + sid, params={"waitSeconds": "10"}
                    ) as response:
                        response.raise_for_status()
                        data = await response.json()
                if data["status"] != "done":
                    result["status"] = data.get("code", data["status"])
                    return result
                if data["id"] != sid:
                    result["status"] = "unexpected_session"
                    return result
                output = data["output"]
            result["status"] = (
                "correct" if output.strip() == code else "wrong_answer"
            )
            result["end"] = time.perf_counter() - started
    except TimeoutError:
        pass
    except (aiohttp.ClientError, KeyError, ValueError):
        result["status"] = "protocol_error"
    return result


async def run(args, root):
    store = accounts.AccountStore.for_project(root)

    def login(name, role="member"):
        user, _ = store.create_user(name, role=role)
        return {"Cookie": f"{server.COOKIE}={store.create_login(user.id)}"}

    admin = login("admin", "admin")
    author = login("author")
    people = [login(f"member{i}") for i in range(args.web)]
    async with (
        launch(root, args.model, args.port) as url,
        AsyncExitStack() as stack,
    ):

        class Site:
            def make_url(self, path):
                return url + path

        http = await stack.enter_async_context(aiohttp.ClientSession())
        key = await publish(Site(), http, store, author, app=True)
        async with http.get(url + "/api/project", headers=author) as response:
            info = await response.json()
            [agent] = [a["name"] for a in info["agents"] if a.get("team")]
            if args.model not in {m["name"] for m in info["models"]}:
                raise RuntimeError("測試端點未列出指定模型")

        async def prepare(headers, web):
            client = await stack.enter_async_context(
                aiohttp.ClientSession(
                    url,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=None),
                )
            )
            stream = None
            if web:
                stream = await client.get("/api/events")
                stream.raise_for_status()
                if b"hello" not in await stream.content.readuntil(b"\n\n"):
                    raise RuntimeError("未收到 SSE 初始事件")
            async with client.get(
                "/api/auth/me" if web else "/api/v1/runs/" + "0" * 32
            ) as response:
                if response.status != (200 if web else 404):
                    raise RuntimeError("預先連線失敗")
                await response.read()
            return client, stream

        clients = []
        async with asyncio.timeout(120):
            for group, web in ((people, True), ([key] * args.api, False)):
                for i in range(0, len(group), 25):
                    clients.extend(
                        await asyncio.gather(
                            *(prepare(h, web) for h in group[i : i + 25])
                        )
                    )
        start = time.perf_counter()
        rows = await asyncio.gather(
            *(
                request(c, s, agent, i, args.timeout)
                for i, (c, s) in enumerate(clients)
            )
        )
        report = {
            "model": args.model,
            "timeoutSeconds": args.timeout,
            "seconds": round(time.perf_counter() - start, 3),
        }
        async with http.get(
            url + "/api/admin/capacity", headers=admin
        ) as response:
            response.raise_for_status()
            report["capacity"] = await response.json()
        for kind in ("web", "api"):
            group = [r for r in rows if r["channel"] == kind]
            if group:
                report[kind] = dict(
                    count=len(group),
                    postHttp=Counter(str(r.get("http", "none")) for r in group),
                    results=Counter(r["status"] for r in group),
                    **{
                        k + "Ms": percentiles([r[k] for r in group if k in r])
                        for k in ("admission", "first", "end")
                    },
                )
        print(json.dumps(report, ensure_ascii=False))
        return all(r["status"] == "correct" for r in rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="gemma-4-31b-fp8")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--web", type=int, default=1)
    parser.add_argument("--api", type=int, default=1)
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    if (
        min(args.web, args.api) < 0
        or not 1 <= args.web + args.api <= 500
        or not 1 <= args.port <= 65535
        or args.timeout <= 0
    ):
        parser.error("總請求數限 1 至 500，請檢查 port 及 timeout")
    if not re.fullmatch(r"[a-zA-Z0-9._/-]{1,128}", args.model):
        parser.error("請指定本機模型代號")
    if not args.run:
        print("僅預覽，加入 --run 才送出合成測試。", vars(args))
    elif not os.getenv("HARNESS_API_KEY"):
        parser.error("請在環境設定測試端點的 HARNESS_API_KEY")
    else:
        with tempfile.TemporaryDirectory() as temp:
            if not asyncio.run(run(args, Path(temp))):
                sys.exit(1)
