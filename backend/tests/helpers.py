"""测试用的小工具：造快照、造假 cv2、造假流水线。"""

from __future__ import annotations

import time
from typing import Any


def make_snapshot(ts: float | None = None, seats: int = 3, occupied: int = 1) -> dict:
    now = time.time() if ts is None else float(ts)
    items = []
    for index in range(seats):
        is_occupied = index < occupied
        items.append(
            {
                "id": f"S{index + 1}",
                "occupied": is_occupied,
                "confidence": 0.9 if is_occupied else 0.0,
                "since": now,
                "personId": index + 1 if is_occupied else None,
            }
        )
    return {
        "ts": now,
        "cameraId": "test-01",
        "source": "test",
        "stats": {
            "total": seats,
            "occupied": occupied,
            "free": seats - occupied,
            "occupancyRate": round(occupied / seats, 4) if seats else 0.0,
        },
        "seats": items,
    }


class FakeCapture:
    """假的 cv2.VideoCapture。"""

    def __init__(self, frames: list[Any], *, opened: bool = True) -> None:
        self._frames = list(frames)
        self._opened = opened
        self.released = False
        self.props: dict[int, float] = {}

    def isOpened(self) -> bool:  # noqa: N802 - 模仿 cv2 的命名
        return self._opened

    def set(self, prop: int, value: float) -> bool:  # noqa: A003
        self.props[prop] = value
        return True

    def get(self, prop: int) -> float:  # noqa: A003
        return 640.0 if prop == FakeCV2.CAP_PROP_FRAME_WIDTH else 480.0

    def read(self):
        if not self._frames:
            return False, None
        return True, self._frames.pop(0)

    def release(self) -> None:
        self.released = True


class FakeCV2:
    CAP_ANY = 0
    CAP_FFMPEG = 1900
    CAP_GSTREAMER = 1800
    CAP_DSHOW = 700
    CAP_MSMF = 1400
    CAP_PROP_FRAME_WIDTH = 3
    CAP_PROP_FRAME_HEIGHT = 4
    CAP_PROP_BUFFERSIZE = 38
    CAP_PROP_OPEN_TIMEOUT_MSEC = 53
    CAP_PROP_READ_TIMEOUT_MSEC = 54

    def __init__(self, captures: list[FakeCapture]) -> None:
        self.captures = list(captures)
        self.requests: list[tuple[Any, int]] = []

    def VideoCapture(self, source, backend=0):  # noqa: N802
        self.requests.append((source, backend))
        if not self.captures:
            return FakeCapture([], opened=False)
        return self.captures.pop(0)


class FakeReceiver:
    """把 sleep 换成"记录 + 立刻返回"，让取帧循环测试跑得飞快。"""

    def __init__(self) -> None:
        self.calls: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.calls.append(seconds)


class FakePipeline:
    def __init__(self, ts_getter=None, states: dict | None = None) -> None:
        self.processed = 0
        self.stopped = False
        self._ts_getter = ts_getter or time.time
        self._states = states or {"S1": {"occupied": True, "confidence": 0.9, "since": 0.0}}
        self._latest: dict | None = None

    def process_frame(self, frame=None) -> dict:  # noqa: ARG002
        self.processed += 1
        self._latest = {
            "ts": float(self._ts_getter()),
            "states": self._states,
            "people": 1,
        }
        return self._latest

    def latest(self) -> dict | None:
        return self._latest

    def stop(self) -> None:
        self.stopped = True


class BlockingCapture:
    """假的取帧循环：一直跑，直到外部要求停止。"""

    def __init__(self, *, fail_after: float | None = None, **kwargs: Any) -> None:
        self.on_frame = kwargs.get("on_frame")
        self.sleep = kwargs.get("sleep") or time.sleep
        self.fail_after = fail_after
        self.started = False
        self.frames = 0

    def run(self, should_stop) -> dict:  # noqa: ANN001
        self.started = True
        started = time.time()
        while not should_stop():
            if self.fail_after is not None and time.time() - started > self.fail_after:
                raise RuntimeError("capture exploded")
            if self.on_frame is not None:
                self.on_frame(None)
                self.frames += 1
            self.sleep(0.01)
        return {}

    def stats_snapshot(self) -> dict:
        return {"frames": self.frames}
