"""SSE 推送会话：心跳、断线补发（Last-Event-ID）、连接数上限。

把 SSE 逻辑从路由里拆出来，一是便于测试（不需要 FastAPI），二是让
「一个连接」成为一个可观测对象：它有队列、有丢弃计数、有存活时间。
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import AsyncIterator

from .config import settings
from .store import StateStore, Subscriber


class ClientLimiter:
    """限制并发 SSE 连接数，防止有人刷新一晚上把服务拖垮。"""

    def __init__(self, limit: int | None = None) -> None:
        self.limit = int(limit if limit is not None else settings.sse_max_clients)
        self._lock = threading.Lock()
        self._active = 0
        self.rejected = 0

    def acquire(self) -> bool:
        with self._lock:
            if self._active >= self.limit:
                self.rejected += 1
                return False
            self._active += 1
            return True

    def release(self) -> None:
        with self._lock:
            self._active = max(0, self._active - 1)

    @property
    def active(self) -> int:
        with self._lock:
            return self._active

    def status(self) -> dict:
        with self._lock:
            return {
                "active": self._active,
                "limit": self.limit,
                "rejected": self.rejected,
            }


def parse_last_event_id(raw: str | None) -> int | None:
    if raw is None:
        return None
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return value if value >= 0 else None


def format_event(snapshot: dict, event: str = "state") -> str:
    payload = json.dumps(snapshot, ensure_ascii=False)
    version = int(snapshot.get("version", 0) or 0)
    return f"id: {version}\nevent: {event}\ndata: {payload}\n\n"


class StreamSession:
    """一次 SSE 连接的生命周期。

    用法::

        async with StreamSession(store, last_event_id=42) as session:
            async for chunk in session.events():
                send(chunk)
    """

    def __init__(
        self,
        store: StateStore,
        *,
        last_event_id: int | None = None,
        heartbeat: float | None = None,
        retry_ms: int | None = None,
        replay_max: int | None = None,
        queue_size: int | None = None,
    ) -> None:
        self.store = store
        self.last_event_id = last_event_id
        self.heartbeat = float(heartbeat if heartbeat is not None else settings.sse_heartbeat)
        self.retry_ms = int(retry_ms if retry_ms is not None else settings.sse_retry_ms)
        self.replay_max = int(replay_max if replay_max is not None else settings.sse_replay_max)
        self.queue_size = queue_size
        self._subscriber: Subscriber | None = None
        self.sent: int = 0
        self.replayed: int = 0
        self.closed = False

    # -- 上下文管理 ---------------------------------------------------
    async def __aenter__(self) -> "StreamSession":
        self._subscriber = self.store.subscribe(self.queue_size)
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:  # noqa: ANN001
        self.closed = True
        self.store.unsubscribe(self._subscriber)
        self._subscriber = None

    # -- 事件流 -------------------------------------------------------
    async def events(self) -> AsyncIterator[str]:
        if self._subscriber is None:
            raise RuntimeError("StreamSession 必须在 async with 里使用")

        # 告诉浏览器重连间隔（EventSource 会遵守 retry 字段）
        yield f"retry: {self.retry_ms}\n\n"

        for chunk in self._replay():
            yield chunk

        # 没有历史可补时，先把手上的当前快照推过去：新开的页面不用等下一个发布周期
        if self.replayed == 0:
            current = self.store.get()
            if int(current.get("version", 0)) > 0:
                self.sent += 1
                yield format_event(current)

        idle = 0.0
        while not self.closed:
            woke = await self._subscriber.wait(self.heartbeat)
            if self.closed:
                break
            if not woke:
                idle += self.heartbeat
                yield f": ping {int(time.time())}\n\n"
                continue
            idle = 0.0
            latest = self._latest_pending()
            if latest is None:
                continue
            self.sent += 1
            yield format_event(latest)

    def _latest_pending(self) -> dict | None:
        """队列里可能堆了多帧，只发最新的一帧（前端只需要当前状态）。"""
        assert self._subscriber is not None
        items = self._subscriber.drain()
        return items[-1] if items else None

    def _replay(self) -> list[str]:
        """按 Last-Event-ID 补发断线期间错过的快照。"""
        if not self.last_event_id or self.replay_max <= 0:
            return []
        missed = self.store.history(since=self.last_event_id, limit=self.replay_max)
        if not missed:
            return []
        # 先补发历史，再把当前快照补上（如果历史被截断）
        chunks = [format_event(snapshot) for snapshot in missed]
        self.replayed = len(chunks)
        self.sent += len(chunks)
        return chunks


async def drain_first(session: StreamSession, limit: int = 1) -> list[str]:
    """测试/脚本辅助：从事件流里取前 N 条消息。"""
    chunks: list[str] = []
    gen = session.events()
    try:
        async for chunk in gen:
            chunks.append(chunk)
            if len(chunks) >= limit:
                break
    finally:
        await gen.aclose()
    return chunks


__all__ = [
    "ClientLimiter",
    "StreamSession",
    "format_event",
    "parse_last_event_id",
    "drain_first",
]
