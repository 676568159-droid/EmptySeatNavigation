"""线程安全的状态快照仓库：版本号 + 历史环形缓冲 + 订阅者分发。

相比骨架版的三个变化（成员5）：

1. **版本号单调递增**，同时保留最近 ``history_size`` 条快照，SSE 断线重连
   可以通过 ``Last-Event-ID`` 补发，不用等下一帧。
2. **订阅者队列有界**：慢客户端不会阻塞发布线程，队列满时丢最旧的并在
   ``dropped`` 里计数，前端只会"跳帧"而不会被拖死。
3. **发布延迟进指标**：``ts`` 到发布时刻的差值就是端到端延迟的一手数据。
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from typing import Any

from .config import settings
from .metrics import metrics

EMPTY_SNAPSHOT: dict[str, Any] = {
    "ts": 0.0,
    "version": 0,
    "cameraId": "",
    "source": "",
    "stats": {"total": 0, "occupied": 0, "free": 0, "occupancyRate": 0.0},
    "seats": [],
}


class Subscriber:
    """一个 SSE 连接对应一个订阅者。

    队列长度一般取 1~8：前端只关心"最新状态"，多余的历史没有意义，
    所以队列满时直接丢最旧的快照，天然实现「合并推送」。
    """

    _ids = iter(range(1, 1 << 30))

    def __init__(self, maxlen: int = 8) -> None:
        self.id = next(Subscriber._ids)
        self.maxlen = max(1, int(maxlen))
        self._items: deque[dict] = deque(maxlen=self.maxlen)
        self._lock = threading.Lock()
        self._event = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self.dropped = 0
        self.delivered = 0
        self.created_at = time.time()
        self.closed = False

    # -- 生命周期 -----------------------------------------------------
    def bind_loop(self, loop: asyncio.AbstractEventLoop | None = None) -> "Subscriber":
        """在事件循环线程里绑定 loop，之后跨线程唤醒才是安全的。"""
        try:
            self._loop = loop or asyncio.get_running_loop()
        except RuntimeError:  # 没有运行中的循环（纯同步测试）
            self._loop = None
        return self

    def close(self) -> None:
        with self._lock:
            self.closed = True
            self._items.clear()
        self._wake()

    # -- 生产者（发布线程 / 事件循环线程都可能） ----------------------
    def put(self, snapshot: dict) -> None:
        with self._lock:
            if self.closed:
                return
            if len(self._items) >= self.maxlen:
                self.dropped += 1
                metrics.inc("sse_coalesced_total")
            self._items.append(snapshot)
        self._wake()

    def _wake(self) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(self._event.set)
        except RuntimeError:  # 循环正在关闭
            return

    # -- 消费者（SSE 协程） -------------------------------------------
    async def wait(self, timeout: float | None = None) -> bool:
        """等待新快照；返回 False 表示超时（此时应发心跳）。"""
        try:
            await asyncio.wait_for(self._event.wait(), timeout)
            return True
        except (asyncio.TimeoutError, TimeoutError):
            return False
        finally:
            self._event.clear()

    def drain(self) -> list[dict]:
        with self._lock:
            items = list(self._items)
            self._items.clear()
        self.delivered += len(items)
        return items

    def latest(self) -> dict | None:
        with self._lock:
            return self._items[-1] if self._items else None

    @property
    def pending(self) -> int:
        with self._lock:
            return len(self._items)

    def status(self) -> dict:
        return {
            "id": self.id,
            "pending": self.pending,
            "dropped": self.dropped,
            "delivered": self.delivered,
            "ageSeconds": round(time.time() - self.created_at, 1),
        }


class StateStore:
    def __init__(
        self,
        history: int | None = None,
        queue_size: int | None = None,
        version_seed: int = 0,
    ) -> None:
        self._lock = threading.RLock()
        self._snapshot: dict = {**EMPTY_SNAPSHOT, "version": int(version_seed)}
        self._history: deque[dict] = deque(
            maxlen=max(1, int(history if history is not None else settings.history_size))
        )
        self._subscribers: dict[int, Subscriber] = {}
        self._queue_size = int(queue_size if queue_size is not None else settings.sse_queue_size)
        self.publish_count = 0
        self.skipped_count = 0
        self.subscribe_count = 0
        self._last_publish_at = 0.0

    # -- 写入 ---------------------------------------------------------
    def seed_version(self, value: int | None = None) -> int:
        """把版本号抬到一个"重启后也不会回退"的起点。

        前端按 ``version`` 单调递增来判断新旧，如果服务重启后版本号从 1 重新
        开始，页面会一直丢弃新快照（大招：答辩中途重启后端，大屏就再也不刷新）。
        这里用启动时刻的毫秒数做种子，保证跨进程也单调。
        """
        seed = int(time.time() * 1000) if value is None else int(value)
        with self._lock:
            current = int(self._snapshot.get("version", 0))
            if seed > current:
                self._snapshot = {**self._snapshot, "version": seed}
            return int(self._snapshot.get("version", 0))

    def publish(self, snapshot: dict) -> dict:
        """写入快照并推进版本号。``snapshot['ts']`` 是采集时刻，用于算延迟。"""
        now = time.time()
        with self._lock:
            version = int(self._snapshot.get("version", 0)) + 1
            snap = dict(snapshot)
            snap["version"] = version
            snap.setdefault("ts", now)
            self._snapshot = snap
            self._history.append(snap)
            self.publish_count += 1
            self._last_publish_at = now
            subscribers = list(self._subscribers.values())

        age_ms = max(0.0, (now - float(snap.get("ts") or now)) * 1000.0)
        metrics.inc("publish_total")
        metrics.gauge("snapshot_age_ms", age_ms)
        metrics.gauge("snapshot_version", version)
        metrics.observe("publish_latency_ms", age_ms)
        metrics.gauge("sse_clients", len(subscribers))

        for subscriber in subscribers:  # 分发在锁外，避免慢客户端拖住发布
            subscriber.put(snap)
        return snap

    def skip(self) -> None:
        """本轮没有新数据（数据源返回 None）。"""
        with self._lock:
            self.skipped_count += 1
        metrics.inc("publish_skipped_total")

    # -- 读取 ---------------------------------------------------------
    def get(self) -> dict:
        with self._lock:
            return dict(self._snapshot)

    @property
    def version(self) -> int:
        with self._lock:
            return int(self._snapshot.get("version", 0))

    @property
    def last_publish_at(self) -> float:
        with self._lock:
            return self._last_publish_at

    def history(self, since: int | None = None, limit: int | None = None) -> list[dict]:
        """按版本号取历史快照。

        since: 只返回 ``version > since`` 的快照（``Last-Event-ID`` 补发用）。
        limit: 只返回最新的 limit 条（取完 since 之后）。
        """
        with self._lock:
            items = list(self._history)
        if since is not None:
            items = [item for item in items if int(item.get("version", 0)) > since]
        if limit is not None and limit >= 0:
            items = items[-limit:] if limit else []
        return [dict(item) for item in items]

    def stats(self) -> dict:
        with self._lock:
            return {
                "version": int(self._snapshot.get("version", 0)),
                "publishCount": self.publish_count,
                "skippedCount": self.skipped_count,
                "historySize": len(self._history),
                "historyCapacity": self._history.maxlen,
                "subscribers": len(self._subscribers),
                "subscribeCount": self.subscribe_count,
                "lastPublishAgeMs": (
                    round((time.time() - self._last_publish_at) * 1000.0, 1)
                    if self._last_publish_at
                    else None
                ),
            }

    # -- 订阅 ---------------------------------------------------------
    def subscribe(self, maxlen: int | None = None) -> Subscriber:
        subscriber = Subscriber(maxlen if maxlen is not None else self._queue_size)
        subscriber.bind_loop()
        with self._lock:
            self._subscribers[subscriber.id] = subscriber
            self.subscribe_count += 1
            count = len(self._subscribers)
        metrics.gauge("sse_clients", count)
        if count > (metrics.gauge_value("sse_clients_peak") or 0):
            metrics.gauge("sse_clients_peak", count)
        metrics.inc("sse_connections_total")
        return subscriber

    def unsubscribe(self, subscriber: Subscriber | None) -> None:
        if subscriber is None:
            return
        subscriber.close()
        with self._lock:
            self._subscribers.pop(subscriber.id, None)
            count = len(self._subscribers)
        metrics.gauge("sse_clients", count)

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    def subscriber_status(self) -> list[dict]:
        with self._lock:
            subscribers = list(self._subscribers.values())
        return [item.status() for item in subscribers]

    # -- 测试与热重载 -------------------------------------------------
    def reset(self) -> None:
        with self._lock:
            for subscriber in self._subscribers.values():
                subscriber.close()
            self._subscribers.clear()
            self._snapshot = dict(EMPTY_SNAPSHOT)
            self._history.clear()
            self.publish_count = 0
            self.skipped_count = 0
            self.subscribe_count = 0
            self._last_publish_at = 0.0
        metrics.gauge("sse_clients", 0)


store = StateStore()
