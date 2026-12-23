"""在應用後端呼叫 Agent Harness。重試同一筆業務請求須沿用相同 request_id。"""

import argparse
import asyncio
import os
import re
from urllib.parse import urlsplit

import aiohttp


async def run(
    base: str,
    token: str,
    text: str,
    request_id: str,
    *,
    subject: str | None = None,
) -> str:
    origin = urlsplit(base)
    if not origin.hostname or not (
        origin.scheme == "https"
        or (
            origin.scheme == "http"
            and origin.hostname in {"localhost", "127.0.0.1", "::1"}
        )
    ):
        raise ValueError("請使用 HTTPS 或本機測試網址。")
    url = base.rstrip("/") + "/api/v1/runs"
    headers = {"Authorization": "Bearer " + token}
    isolated = re.fullmatch(r"ah_user_[A-Za-z0-9_-]{43}", token)
    if isolated or subject is not None:
        if not isolated or not re.fullmatch("[a-f0-9]{32}", subject or ""):
            raise ValueError("請核對應用金鑰與使用者代號。")
        headers["X-Harness-Subject"] = subject
    async with (
        asyncio.timeout(120),
        aiohttp.ClientSession(headers=headers) as client,
    ):
        for attempt in range(4):
            async with client.post(
                url,
                json={"text": text},
                headers={"Idempotency-Key": request_id},
                allow_redirects=False,
            ) as response:
                if response.status in (200, 202):
                    result = await response.json()
                    break
                if response.status not in (429, 503) or attempt == 3:
                    raise RuntimeError(f"送出任務失敗 HTTP {response.status}")
                delay = int(response.headers.get("Retry-After", "1"))
            await asyncio.sleep(max(delay, 2**attempt))
        while result["status"] == "running":
            async with client.get(
                url + "/" + result["id"],
                params={"waitSeconds": "5"},
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    raise RuntimeError(f"查詢失敗 HTTP {response.status}")
                result = await response.json()
            # 舊站可能忽略 waitSeconds，避免立即重送。
            if result["status"] == "running":
                await asyncio.sleep(0.5)
        if result.get("code") == "queue_timeout":
            raise TimeoutError("排隊逾時，尚未執行。原識別碼可查詢此終態。")
        if result["status"] != "done":
            raise RuntimeError(f"任務未完成，狀態為 {result['status']}")
        return result["output"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request_id")
    parser.add_argument("text")
    args = parser.parse_args()
    print(
        asyncio.run(
            run(
                os.environ["AGENT_SERVICE_URL"],
                os.environ["AGENT_SERVICE_TOKEN"],
                args.text,
                args.request_id,
                subject=os.environ.get("AGENT_SERVICE_SUBJECT"),
            )
        )
    )
