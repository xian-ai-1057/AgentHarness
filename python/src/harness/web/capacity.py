"""單一 Web 程序的回合與等待上限。同步登記名額，避免重複派送。"""

import asyncio
import os
import uuid
from collections import Counter
from collections import OrderedDict
from dataclasses import dataclass


def _limit(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.environ.get(name, str(default))
    if not raw.isascii() or not raw.isdecimal() or int(raw) < minimum:
        raise ValueError(f"{name} 必須是大於等於 {minimum} 的整數")
    return int(raw)


@dataclass(eq=False)
class Slot:
    owner: str
    limit: int
    ready: asyncio.Future[None] | None = None
    deadline: float = 0


class RunCapacity:
    """等工具核准仍占用執行名額。選配短暫排隊，有額度的身分輪流取得名額，同一身分依序執行。"""

    def __init__(self, *, local: bool) -> None:
        self.total = _limit("HARNESS_MAX_RUNS", 100)
        self.per_user = min(
            self.total,
            _limit("HARNESS_MAX_RUNS_PER_USER", self.total if local else 5),
        )
        self.per_app = min(
            self.total, _limit("HARNESS_MAX_RUNS_PER_APP", self.per_user)
        )
        self.max_queued = _limit("HARNESS_MAX_QUEUED_RUNS", 0, minimum=0)
        self.per_owner = min(
            self.max_queued,
            _limit("HARNESS_MAX_QUEUED_PER_OWNER", 5),
        )
        self.wait_seconds = _limit("HARNESS_QUEUE_TIMEOUT_SECONDS", 30)
        self._waiting: OrderedDict[str, dict[Slot, None]] = OrderedDict()
        self._queued = 0
        self.peak_queued = self.timeouts = self.enqueued = 0
        self.app_rejections = 0
        self._owners: Counter[str] = Counter()
        self.active = self.peak = self.started = 0
        self.user_rejections = self.global_rejections = 0
        self.slow_streams = 0
        self.draining = False
        self.rejected_draining = 0
        self.revision = uuid.uuid4().hex

    def set_draining(self, enabled: bool) -> None:
        # 只影響新回合。已登記名額的 task 仍須能取得執行機會。
        self.revision = uuid.uuid4().hex
        self.draining = enabled

    def _available(self, slot: Slot) -> bool:
        return (
            self.active < self.total and self._owners[slot.owner] < slot.limit
        )

    def rejection(self, owner: str, *, app: bool = False) -> int | None:
        if self._available(Slot(owner, self.per_app if app else self.per_user)):
            return None
        if self.active >= self.total and self._queued >= self.max_queued:
            self.global_rejections += 1
            return 503
        if len(self._waiting.get(owner, {})) >= self.per_owner:
            if app:
                self.app_rejections += 1
            else:
                self.user_rejections += 1
            return 429
        if self._queued >= self.max_queued:
            self.global_rejections += 1
            return 503
        return None

    def start(self, owner: str, *, app: bool) -> Slot:
        slot = Slot(owner, self.per_app if app else self.per_user)
        self.started += 1
        if self._available(slot):
            self._activate(slot)
        else:
            loop = asyncio.get_running_loop()
            slot.ready = loop.create_future()
            slot.deadline = loop.time() + self.wait_seconds
            self._waiting.setdefault(owner, {})[slot] = None
            self._queued += 1
            self.enqueued += 1
            self.peak_queued = max(self.peak_queued, self._queued)
        return slot

    def _activate(self, slot: Slot) -> None:
        self._owners[slot.owner] += 1
        self.active += 1
        self.peak = max(self.active, self.peak)

    async def wait(self, slot: Slot) -> bool:
        assert slot.ready is not None
        try:
            async with asyncio.timeout_at(slot.deadline):
                await slot.ready
            # event loop 忙碌時，喚醒可能已過期限。
            if asyncio.get_running_loop().time() < slot.deadline:
                return True
        except TimeoutError:
            pass
        self.timeouts += 1
        return False

    def _dequeue(self, slot: Slot) -> None:
        queue = self._waiting[slot.owner]
        del queue[slot]
        self._queued -= 1
        if not queue:
            del self._waiting[slot.owner]

    def finish(self, slot: Slot) -> None:
        # task 可能在第一次執行前、等候中或已取得名額但尚未醒來時被取消。
        if slot in self._waiting.get(slot.owner, {}):
            self._dequeue(slot)
            return
        self._owners[slot.owner] -= 1
        if not self._owners[slot.owner]:
            del self._owners[slot.owner]
        self.active -= 1
        # 同一個應用大量排隊時，其他身分不用等它整批執行完。
        for owner, queue in self._waiting.items():
            if self._owners[owner] >= next(iter(queue)).limit:
                continue
            for other in queue:
                ready = other.ready
                assert ready is not None
                if ready.done():
                    continue
                self._dequeue(other)
                if owner in self._waiting:
                    self._waiting.move_to_end(owner)
                self._activate(other)
                ready.set_result(None)
                return

    def snapshot(self) -> dict[str, int | str]:
        data: dict[str, int | str] = {
            "draining": self.draining,
            "revision": self.revision,
            "rejectedDraining": self.rejected_draining,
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
        if self.max_queued:
            data.update(
                maxQueued=self.max_queued,
                maxQueuedPerOwner=self.per_owner,
                queueTimeoutSeconds=self.wait_seconds,
                queued=self._queued,
                peakQueued=self.peak_queued,
                enqueued=self.enqueued,
                queueTimeouts=self.timeouts,
            )
        return data
