"""进程内运行时状态（由 main.py 在启动时填充，路由只读）。"""

from __future__ import annotations

import time
from typing import Any


class Runtime:
    def __init__(self) -> None:
        self.layout: dict[str, Any] = {}
        self.source: Any = None
        self.source_name: str = "mock"
        self.source_status: dict[str, Any] = {}
        self.degraded: bool = False
        self.started_at: float = time.time()

    def reset(self) -> None:
        self.layout = {}
        self.source = None
        self.source_name = "mock"
        self.source_status = {}
        self.degraded = False
        self.started_at = time.time()

    def describe(self) -> dict:
        return {
            "source": self.source_name,
            "degraded": self.degraded,
            "seats": len(self.layout.get("seats", [])),
            "uptime": round(time.time() - self.started_at, 1),
            "status": self.source_status.get("status"),
        }


runtime = Runtime()
