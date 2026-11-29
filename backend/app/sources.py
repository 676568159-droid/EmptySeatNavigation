"""座位状态数据源：mock / file / vision，统一接口为 poll() -> 快照 dict | None。"""

from __future__ import annotations

import json
import logging
import time

from .config import settings
from .simulator import Simulator
from .snapshot import build_snapshot

log = logging.getLogger("seat.source")


class MockSource:
    """内置模拟器：零依赖、开箱即用。"""

    name = "mock"

    def __init__(self, layout: dict) -> None:
        self.layout = layout
        self.sim = Simulator(layout)

    def poll(self) -> dict:
        return self.sim.tick()


class FileSource:
    """读取视觉进程写出的 data/state.json（推荐团队并行开发用）。"""

    name = "file"

    def __init__(self, layout: dict) -> None:
        self.layout = layout
        self._mtime: float | None = None

    def poll(self) -> dict | None:
        p = settings.state_file
        try:
            mtime = p.stat().st_mtime
        except OSError:
            return None
        if mtime == self._mtime:
            return None
        self._mtime = mtime
        try:
            data = json.loads(p.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("cannot read state file %s: %s", p, exc)
            return None
        if not isinstance(data, dict) or not isinstance(data.get("seats"), list):
            log.warning("state file has unexpected shape: %s", p)
            return None
        data.setdefault("ts", time.time())
        data.setdefault("cameraId", self.layout.get("cameraId", ""))
        data.setdefault("source", "file")
        return data


class VisionSource:
    """进程内直接运行视觉流水线（需要 opencv / ultralytics）。"""

    name = "vision"

    def __init__(self, layout: dict) -> None:
        from vision.pipeline import CanteenPipeline  # 延迟导入，缺少依赖时可以降级

        detector = None
        try:
            from vision.detector import YoloDetector

            detector = YoloDetector()
        except Exception as exc:  # noqa: BLE001 - 缺依赖时退回 MockDetector
            log.warning("YoloDetector unavailable (%s), using MockDetector", exc)

        self.pipe = CanteenPipeline(
            layout,
            video_source=settings.video_source,
            detector=detector,
            fps=settings.vision_fps,
        ).start()
        self._last_ts = 0.0

    def poll(self) -> dict | None:
        raw = self.pipe.latest()
        if not raw or raw["ts"] == self._last_ts:
            return None
        self._last_ts = raw["ts"]
        return build_snapshot(self.layout, raw["states"], ts=raw["ts"], source="vision")

    def stop(self) -> None:
        self.pipe.stop()


def build_source(layout: dict):
    kind = settings.source
    if kind == "vision":
        try:
            return VisionSource(layout)
        except Exception:  # noqa: BLE001
            log.exception("vision source init failed, falling back to mock")
            return MockSource(layout)
    if kind == "file":
        return FileSource(layout)
    return MockSource(layout)
