"""演示用座位状态模拟器：没有摄像头也能跑通前后端。

设计目标：
- 开箱即用（默认数据源），让前端/后端可以第一天就联调；
- 状态变化有节奏，不要每帧乱闪；
- 饭点（11:30-13:30 / 17:00-19:30）占用率更高，演示更真实。
"""

from __future__ import annotations

import json
import math
import random
import time

from .snapshot import build_snapshot


class Simulator:
    def __init__(self, layout: dict, seed: int | None = None, occupancy: float = 0.45) -> None:
        self.layout = layout
        self._rng = random.Random(seed)
        self._states: dict[str, dict] = {}
        now = time.time()
        for seat in layout.get("seats", []):
            occupied = self._rng.random() < occupancy
            self._states[seat["id"]] = {
                "occupied": occupied,
                "confidence": round(self._rng.uniform(0.76, 0.99), 3),
                "since": now,
                "personId": self._rng.randint(1, 80) if occupied else None,
                "_next": now + self._rng.uniform(20.0, 150.0),
            }

    @staticmethod
    def _meal_factor(ts: float) -> float:
        lt = time.localtime(ts)
        hour = lt.tm_hour + lt.tm_min / 60.0

        def bump(center: float, width: float) -> float:
            return math.exp(-(((hour - center) / width) ** 2))

        return min(1.0, 0.3 + bump(12.2, 1.1) + bump(18.0, 1.3))

    def tick(self) -> dict:
        now = time.time()
        factor = self._meal_factor(now)
        flip_p = 0.45 + 0.4 * factor  # 饭点翻台更频繁

        for st in self._states.values():
            if now < st["_next"]:
                continue
            st["_next"] = now + self._rng.uniform(25.0, 160.0)
            if self._rng.random() > flip_p:
                continue
            st["occupied"] = not st["occupied"]
            st["since"] = now
            st["confidence"] = round(self._rng.uniform(0.70, 0.99), 3)
            st["personId"] = self._rng.randint(1, 80) if st["occupied"] else None

        public = {
            sid: {k: v for k, v in st.items() if not k.startswith("_")}
            for sid, st in self._states.items()
        }
        return build_snapshot(self.layout, public, ts=now, source="mock")
