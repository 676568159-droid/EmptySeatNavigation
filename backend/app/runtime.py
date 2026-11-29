"""进程内运行时状态（由 main.py 在启动时填充）。"""

from __future__ import annotations

import time
from typing import Any


class Runtime:
    def __init__(self) -> None:
        self.layout: dict[str, Any] = {}
        self.source: Any = None
        self.source_name: str = "mock"
        self.started_at: float = time.time()


runtime = Runtime()
