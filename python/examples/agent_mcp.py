"""本機練習用的外部 Agent。只接受工具層服務金鑰，不存對話。"""

import argparse
import asyncio
import os
import secrets

from mcp.server.mcpserver import Context
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

import harness

server = MCPServer("calculator")
agent = harness.Agent(
    name="calculator",
    instructions="只做簡單的整數加法，只回傳整數答案。其他問題請回覆不支援。",
    model_params={"temperature": 0},
    max_turns=1,
)


async def answer(text: str) -> str:
    """接既有 Agent 時，只需要替換這個函式。"""
    result = await harness.run(agent, text)
    if result.stop_reason != "end_turn" or not result.output:
        raise ToolError("沒有取得完整結果。")
    return result.output


@server.tool()
async def calculate(text: str, ctx: Context) -> str:
    """計算整數加法。"""
    expected = os.environ.get("MCP_CALC_TOKEN")
    auth = ctx.request_context.request.headers.get("authorization", "")
    if not expected or not secrets.compare_digest(
        auth.encode(), ("Bearer " + expected).encode()
    ):
        raise ToolError("需要測試用服務金鑰。")
    if not text.strip() or len(text) > 4000:
        raise ToolError("請提供 1 到 4000 字。")
    try:
        async with asyncio.timeout(45):
            return await answer(text)
    except Exception:
        raise ToolError("試算失敗。") from None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8791)
    args = parser.parse_args()
    if not os.environ.get("MCP_CALC_TOKEN"):
        parser.error("請設定 MCP_CALC_TOKEN")
    server.run("streamable-http", host="127.0.0.1", port=args.port)
