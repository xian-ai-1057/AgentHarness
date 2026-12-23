"""單一 Web 程序的對話上限。只在同一個 event loop 上同步檢查和登記。"""

import os
from collections import Counter


def _limit(name: str, default: int) -> int:
    raw = os.environ.get(name, str(default))
    if not raw.isascii() or not raw.isdecimal() or int(raw) < 1:
        raise ValueError(f"{name} 必須是正整數")
    return int(raw)


class RunCapacity:
    """計算進行中的回合，含等待使用者核准的回合。沒有無限等待佇列。"""

    def __init__(self, *, local: bool) -> None:
        self.total = _limit("HARNESS_MAX_RUNS", 100)
        self.per_user = min(
            self.total,
            _limit("HARNESS_MAX_RUNS_PER_USER", self.total if local else 5),
        )
        self.per_app = min(
            self.total, _limit("HARNESS_MAX_RUNS_PER_APP", self.per_user)
        )
        self.app_rejections = 0
        self._owners: Counter[str] = Counter()
        self.active = self.peak = self.started = 0
        self.user_rejections = self.global_rejections = 0
        self.slow_streams = 0

    def rejection(self, owner: str, *, app: bool = False) -> int | None:
        if self.active >= self.total:
            self.global_rejections += 1
            return 503
        if self._owners[owner] >= (self.per_app if app else self.per_user):
            if app:
                self.app_rejections += 1
            else:
                self.user_rejections += 1
            return 429
        return None

    def start(self, owner: str) -> None:
        self._owners[owner] += 1
        self.active += 1
        self.started += 1
        self.peak = max(self.active, self.peak)

    def finish(self, owner: str) -> None:
        self._owners[owner] -= 1
        if not self._owners[owner]:
            del self._owners[owner]
        self.active -= 1

    def snapshot(self) -> dict[str, int]:
        return {
            "maxRuns": self.total,
            "maxRunsPerUser": self.per_user,
            "maxRunsPerApp": self.per_app,
            "rejectedPerApp": self.app_rejections,
            "active": self.active,
            "peak": self.peak,
            "started": self.started,
            "rejectedPerUser": self.user_rejections,
            "rejectedGlobal": self.global_rejections,
            "slowStreams": self.slow_streams,
        }
