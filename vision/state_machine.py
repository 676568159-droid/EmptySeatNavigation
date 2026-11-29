"""座位状态机：连续 N 帧一致才切换，避免空位闪烁。

这是答辩时最好讲的「小创新」：
- 单帧检测抖动 → 空位忽有忽无 → 用户跑到跟前发现被占；
- 引入滞回（hysteresis）后，状态更稳，误报明显下降。
"""

from __future__ import annotations

import time


class SeatStateMachine:
    def __init__(self, seat_ids: list[str], confirm_frames: int = 3, release_frames: int = 3) -> None:
        self.confirm_frames = max(1, confirm_frames)
        self.release_frames = max(1, release_frames)
        now = time.time()
        self._state: dict[str, dict] = {
            sid: {"occupied": False, "confidence": 0.0, "since": now, "_streak": 0}
            for sid in seat_ids
        }

    def update(self, occupied_ids: set[str], confidences: dict[str, float], ts: float | None = None) -> dict:
        now = float(ts if ts is not None else time.time())
        for sid, st in self._state.items():
            seen = sid in occupied_ids
            if seen:
                st["confidence"] = round(float(confidences.get(sid, 0.0)), 3)
            # 用带符号计数：正数表示「连续看到人」，负数表示「连续没看到人」
            if seen == st["occupied"]:
                st["_streak"] = 0
                continue
            st["_streak"] += 1 if seen else -1
            need = self.confirm_frames if seen else -self.release_frames
            crossed = st["_streak"] >= self.confirm_frames if seen else st["_streak"] <= -self.release_frames
            if crossed:
                st["occupied"] = seen
                st["since"] = now
                st["_streak"] = 0
                if not seen:
                    st["confidence"] = 0.0
        return {
            sid: {
                "occupied": st["occupied"],
                "confidence": st["confidence"],
                "since": st["since"],
            }
            for sid, st in self._state.items()
        }
