"""部署端核可的外部 Agent。沿用 MCP 連線，只公開一個文字工具。"""

import asyncio
import dataclasses
import os
import pathlib
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import pydantic
import yaml

from harness import classification
from harness import mcp_servers
from harness import tools

ENV = "HARNESS_EXTERNAL_AGENTS"


class Endpoint(pydantic.BaseModel):
    """部署時固定目的地、工具和允許的資料等級。"""

    model_config = pydantic.ConfigDict(extra="forbid", strict=True, frozen=True)
    url: str
    tool: str = pydantic.Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    description: str = pydantic.Field(min_length=1, max_length=200)
    maxLevel: str
    resultLevel: str
    maxConcurrent: int = pydantic.Field(default=5, ge=1, le=1000)
    timeoutSeconds: int = pydantic.Field(default=60, ge=1, le=300)
    tokenEnv: str | None = pydantic.Field(
        default=None, pattern=r"^MCP_[A-Z0-9_]+_TOKEN$"
    )

    @pydantic.field_validator("url")
    @classmethod
    def endpoint(cls, value: str) -> str:
        u = urlsplit(value)
        local = u.hostname in ("127.0.0.1", "localhost", "::1")
        if (
            not u.hostname
            or u.username is not None
            or u.query
            or u.fragment
            or not u.path
            or u.port == 0
            or "\\" in value
            or "${" in value
            or any(c.isspace() or not c.isprintable() for c in value)
            or not (u.scheme == "https" or (local and u.scheme == "http"))
        ):
            raise ValueError(
                "請使用 HTTPS 或本機 MCP 端點，不含帳密、query 和 fragment。"
            )
        return value

    def connect(self, name: str, startup: float) -> mcp_servers.McpConnection:
        headers = {}
        if self.tokenEnv:
            token = os.environ.get(self.tokenEnv)
            if not token or not re.fullmatch(r"[!-~]+", token):
                raise ValueError("尚未設定外部 Agent 的服務金鑰。")
            headers["Authorization"] = "Bearer " + token
        try:
            conn = mcp_servers.connect(
                name,
                url=self.url,
                headers=headers,
                exact_url=True,
                startup_timeout_seconds=min(startup, self.timeoutSeconds),
                # Web 層先依核可期限取消。避免 SDK 的讀取逾時同時觸發，
                # 讓背景連線有時間送出取消通知，讀取上限只用作備援。
                timeout_seconds=self.timeoutSeconds + 2,
            )
        except Exception:
            raise ValueError(
                "外部 Agent 連線失敗，請檢查核可端點與服務金鑰。"
            ) from None
        matches = [t for t in conn.tools if t.name == self.tool]
        if len(matches) != 1 or not _supports_text(matches[0].parameters):
            conn.close()
            raise ValueError("核可的工具不存在或不支援單一 text 參數。")
        conn.tools = [Remote(name, self, matches[0]).tool()]
        return conn


def _supports_text(schema: dict[str, Any]) -> bool:
    props = schema.get("properties")
    required = schema.get("required", [])
    return (
        isinstance(props, dict)
        and isinstance(props.get("text"), dict)
        and props["text"].get("type") == "string"
        and isinstance(required, list)
        and all(k == "text" for k in required)
    )


def load(policy: classification.Policy | None) -> dict[str, Endpoint] | None:
    path = os.environ.get(ENV)
    if path is None:
        return None
    try:
        config = yaml.safe_load(pathlib.Path(path).read_text(encoding="utf-8"))
        endpoints = pydantic.TypeAdapter(dict[str, Endpoint]).validate_python(
            config
        )
        for name, entry in endpoints.items():
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,39}", name):
                raise ValueError
            if (
                not policy
                or min(
                    policy.rank(entry.maxLevel), policy.rank(entry.resultLevel)
                )
                < 0
            ):
                raise ValueError
        return endpoints
    except (OSError, ValueError, yaml.YAMLError):
        raise ValueError(
            f"{ENV} 設定錯誤，請檢查檔案、端點及 dataClassification 等級。"
        ) from None


@dataclasses.dataclass
class Remote:
    name: str
    endpoint: Endpoint
    target: tools.Tool
    active: int = 0

    def tool(self) -> tools.Tool:
        # 遠端回傳的說明與參數不直接送進模型。
        return tools.Tool(
            name="ask_" + self.name,
            description=self.endpoint.description,
            parameters={
                "type": "object",
                "properties": {"text": {"type": "string", "maxLength": 4000}},
                "required": ["text"],
                "additionalProperties": False,
            },
            func=self,
            needs_approval=True,
            force_approval=True,
        )

    def __call__(self, **kwargs: Any) -> str:
        raise tools.ToolError("外部 Agent 必須由網頁對話核准。")

    def bind(
        self,
        tool: tools.Tool,
        allowed: Callable[[], bool],
        audit: Callable[[], None],
    ) -> tools.Tool:
        endpoint = self.endpoint

        def check(args: dict[str, Any], _context: Any) -> str | None:
            text = args.get("text")
            if (
                set(args) != {"text"}
                or not isinstance(text, str)
                or not text.strip()
                or len(text) > 4000
            ):
                return "外部 Agent 只接受 1 到 4000 字的 text。"
            tracker = classification.current()
            if not allowed() or tracker is None:
                return "外部 Agent 授權或分級設定已失效。"
            limit = tracker.policy.rank(endpoint.maxLevel)
            if (
                limit < 0
                or tracker.policy.rank(endpoint.resultLevel) < 0
                or tracker.rank > limit
            ):
                return "外部 Agent 不可處理這個資料等級。"
            return None

        async def call(**args: Any) -> str:
            # 核准期間可能停用、換線、撤權或因其他工具提高等級。
            problem = check(args, None)
            if problem:
                raise tools.ToolError(problem)
            # 同一條連線由 Web 事件迴圈共用。滿載時不保留已核准的文字排隊。
            if self.active >= endpoint.maxConcurrent:
                raise tools.ToolError("外部 Agent 已滿載，請稍後再試。")
            self.active += 1
            try:
                audit()
                async with asyncio.timeout(endpoint.timeoutSeconds):
                    result = await self.target.func(text=args["text"])
            except TimeoutError:
                raise tools.ToolError(
                    "外部 Agent 逾時，請確認遠端狀態。"
                ) from None
            except Exception:
                raise tools.ToolError(
                    "外部 Agent 呼叫失敗，請確認遠端狀態。"
                ) from None
            finally:
                self.active -= 1
            classification.note(
                endpoint.resultLevel, f"外部 Agent「{self.name}」"
            )
            return result

        return dataclasses.replace(tool, func=call, precheck=check)
