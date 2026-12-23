"""同一個 Web 程序內，依身分合併模型清單查詢。"""

import asyncio
import logging
import os
import time
from dataclasses import dataclass

from harness import llm
from harness import model_catalog
from harness import providers

_LOG = logging.getLogger(__name__)


@dataclass
class _Entry:
    pending: asyncio.Event | None = None
    expires: float = 0
    models: frozenset[str] | None = None


class ModelAccess:
    def __init__(self):
        mode = os.getenv("HARNESS_REQUIRE_MODEL_LIST", "0")
        if mode not in ("0", "1"):
            raise ValueError("HARNESS_REQUIRE_MODEL_LIST 必須為 0 或 1")
        self.required = mode == "1"
        raw = os.getenv("HARNESS_MODEL_ACCESS_TTL_SECONDS", "300")
        if not raw.isascii() or not raw.isdecimal() or not 1 <= int(raw) <= 300:
            raise ValueError(
                "HARNESS_MODEL_ACCESS_TTL_SECONDS 必須是 1 到 300 的整數"
            )
        self.ttl = int(raw)
        self._entries: dict[str, _Entry] = {}

    def clear(self):
        self._entries.clear()

    def remove(self, owner: str):
        self._entries.pop(owner, None)

    def allowed(self, owner: str) -> frozenset[str] | None:
        entry = self._entries.get(owner)
        if (
            providers.uses_endpoint()
            and entry
            and entry.expires > time.monotonic()
            and entry.models
        ):
            return entry.models
        # None 表示由中台最終判定。要求明列時，未知也不能放行。
        return frozenset() if self.required else None

    async def refresh(self, owner: str, caller: llm.Caller | None) -> bool:
        """回傳是否曾等待查詢。中途重設連線時丟棄舊結果並重查。"""
        waited = False
        while providers.uses_endpoint():
            entry = self._entries.get(owner)
            if entry is None:
                entry = self._entries[owner] = _Entry()
            if entry.expires > time.monotonic():
                break
            waited = True
            # 查詢完成時同時通知所有等候者，避免每筆請求輪流取得鎖。
            # 發起者取消時由下一位接手；等候者取消不影響其他人。
            if entry.pending is not None:
                await entry.pending.wait()
                continue
            entry.pending = asyncio.Event()
            try:
                await self._fetch(entry, caller)
            finally:
                entry.pending.set()
                entry.pending = None
            if self._entries.get(owner) is entry:
                break
        return waited

    async def _fetch(self, entry: _Entry, caller: llm.Caller | None):
        headers = None
        if caller is not None:
            headers = {
                llm.END_USER_HEADER: caller.headers()[llm.END_USER_HEADER]
            }
        try:
            found = await asyncio.wait_for(
                model_catalog.list_models(
                    providers.ENDPOINT, extra_headers=headers
                ),
                5,
            )
        except Exception as error:  # noqa: BLE001
            _LOG.warning(
                "向模型中台查詢可用的模型失敗：%s", type(error).__name__
            )
            entry.models = None
            entry.expires = time.monotonic() + min(60, self.ttl)
            return
        names = {item.name for item in found}
        names |= {llm.PROXY_PREFIX + name for name in names}
        entry.models = frozenset(names)
        entry.expires = time.monotonic() + self.ttl
