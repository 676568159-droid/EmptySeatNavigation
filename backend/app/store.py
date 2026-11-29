"""线程安全的状态快照仓库 + 版本号（供 SSE 判断是否有更新）。"""

from __future__ import annotations

import threading


class StateStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._snapshot: dict = {
            "ts": 0.0,
            "version": 0,
            "cameraId": "",
            "source": "",
            "stats": {"total": 0, "occupied": 0, "free": 0, "occupancyRate": 0.0},
            "seats": [],
        }

    def publish(self, snapshot: dict) -> dict:
        with self._lock:
            version = int(self._snapshot.get("version", 0)) + 1
            snap = dict(snapshot)
            snap["version"] = version
            self._snapshot = snap
            return snap

    def get(self) -> dict:
        with self._lock:
            return dict(self._snapshot)

    @property
    def version(self) -> int:
        with self._lock:
            return int(self._snapshot.get("version", 0))


store = StateStore()
