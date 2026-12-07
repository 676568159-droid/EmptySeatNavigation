"""座位状态数据源：mock / file / vision，统一接口是 ``poll() -> 快照 dict | None``。

三种模式的定位没变，但都补上了「我是不是还活着」这件事（成员5）：

- ``mock``：永远健康，但 ``status()['simulated']=True``，前端/答辩一眼能看出不是实拍；
- ``file``：读 ``data/state.json``，文件长时间不更新就报 ``stale``，
  避免视觉进程挂了以后后端还拿旧文件冒充实时；
- ``vision``：交给 :class:`~backend.app.supervisor.InferenceWorker` 托管，
  支持崩溃重启、断流重连与降级说明。
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from .config import settings
from .metrics import metrics
from .simulator import Simulator
from .snapshot import build_snapshot

log = logging.getLogger("seat.source")


class BaseSource:
    name = "base"

    #: 是否模拟数据（答辩/演示时用来区别于真实画面）
    simulated = False

    def poll(self) -> dict | None:  # pragma: no cover - 抽象方法
        raise NotImplementedError

    def stop(self) -> None:
        return None

    def status(self) -> dict:
        return {"name": self.name, "status": "ok", "stale": False, "degraded": False}

    @property
    def healthy(self) -> bool:
        state = self.status()
        return state.get("status") == "ok" and not state.get("stale")


class MockSource(BaseSource):
    """内置模拟器：零依赖、开箱即用。"""

    name = "mock"
    simulated = True

    def __init__(self, layout: dict, *, reason: str | None = None) -> None:
        self.layout = layout
        self.sim = Simulator(layout)
        self.ticks = 0
        self.reason = reason
        self.created_at = time.time()

    def poll(self) -> dict:
        self.ticks += 1
        metrics.inc("source_mock_ticks_total")
        return self.sim.tick()

    def status(self) -> dict:
        return {
            "name": self.name,
            "status": "ok",
            "stale": False,
            "degraded": bool(self.reason),
            "simulated": True,
            "ticks": self.ticks,
            "uptimeSeconds": round(time.time() - self.created_at, 1),
            "fallbackReason": self.reason,
        }


class FileSource(BaseSource):
    """读取视觉进程写出的 ``data/state.json``（团队并行开发 / 生产推荐拓扑）。"""

    name = "file"

    def __init__(self, layout: dict) -> None:
        self.layout = layout
        self._mtime: float | None = None
        self.reads = 0
        self.errors = 0
        self.last_error: str | None = None
        self.last_read_at: float | None = None

    def poll(self) -> dict | None:
        path = settings.state_file
        try:
            mtime = path.stat().st_mtime
        except OSError:
            self.last_error = f"state file not found: {path}"
            return None
        if mtime == self._mtime:
            return None
        self._mtime = mtime
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            self.errors += 1
            self.last_error = f"cannot read state file: {exc!r}"
            metrics.inc("source_file_errors_total")
            log.warning("cannot read state file %s: %s", path, exc)
            return None
        if not isinstance(data, dict) or not isinstance(data.get("seats"), list):
            self.errors += 1
            self.last_error = "state file has unexpected shape"
            metrics.inc("source_file_errors_total")
            log.warning("state file has unexpected shape: %s", path)
            return None
        data.setdefault("ts", time.time())
        data.setdefault("cameraId", self.layout.get("cameraId", ""))
        data.setdefault("source", "file")
        self.reads += 1
        self.last_read_at = time.time()
        self.last_error = None
        metrics.inc("source_file_reads_total")
        return data

    def status(self) -> dict:
        path = settings.state_file
        try:
            age = max(0.0, time.time() - path.stat().st_mtime)
        except OSError:
            age = None
        stale = bool(age is not None and age > settings.file_stale_after)
        missing = age is None
        return {
            "name": self.name,
            "status": "missing" if missing else ("stale" if stale else "ok"),
            "stale": stale or missing,
            "degraded": stale or missing,
            "simulated": False,
            "path": str(path),
            "fileAgeSeconds": round(age, 2) if age is not None else None,
            "staleAfterSeconds": settings.file_stale_after,
            "reads": self.reads,
            "errors": self.errors,
            "lastError": self.last_error,
        }


class VisionSource(BaseSource):
    """进程内运行视觉流水线（需要 opencv / ultralytics，由看门狗托管）。"""

    name = "vision"

    def __init__(self, layout: dict) -> None:
        from .supervisor import InferenceWorker  # 避免循环导入

        self.layout = layout
        self.worker = InferenceWorker(
            layout,
            video_source=settings.video_source_value,
            fps=settings.vision_fps,
            detector_kind=settings.vision_detector,
            model=settings.vision_model,
            backend=settings.video_backend,
            loop_file=settings.video_loop,
            open_timeout_ms=settings.video_open_timeout_ms,
            read_timeout_ms=settings.video_read_timeout_ms,
            buffer_size=settings.video_buffer_size,
            stale_after=settings.vision_stale_after,
            restart_backoff=settings.vision_restart_backoff,
            backoff_max=settings.vision_backoff_max,
        ).start()
        self._last_ts = 0.0
        self.snapshots = 0

    def poll(self) -> dict | None:
        raw = self.worker.latest()
        if not raw:
            return None
        ts = float(raw.get("ts") or 0.0)
        if ts <= self._last_ts:
            return None
        self._last_ts = ts
        self.snapshots += 1
        return build_snapshot(self.layout, raw.get("states") or {}, ts=ts, source="vision")

    def status(self) -> dict:
        data = self.worker.status()
        degraded = bool(data.get("degraded"))
        stale = bool(data.get("stale"))
        if degraded:
            state = "degraded"
        elif stale:
            state = "stale"
        else:
            state = "ok"
        data.update(
            {
                "name": self.name,
                "status": state,
                "simulated": data.get("detector") == "mock",
                "snapshots": self.snapshots,
            }
        )
        return data

    def stop(self) -> None:
        self.worker.stop()


def build_source(layout: dict, *, kind: str | None = None) -> BaseSource:
    """按 ``SEAT_SOURCE`` 造数据源，vision 初始化失败时按配置降级。"""
    selected = (kind or settings.source or "mock").strip().lower()
    if selected == "vision":
        try:
            source = VisionSource(layout)
            log.info("vision source ready: %s", source.status().get("detector"))
            return source
        except Exception as exc:  # noqa: BLE001 - 初始化失败不该让服务起不来
            metrics.inc("source_vision_init_failed_total")
            log.exception("vision source init failed")
            if not settings.allow_mock_fallback:
                raise
            reason = f"vision 数据源初始化失败，已降级为 mock：{exc!r}"
            log.error(reason)
            return MockSource(layout, reason=reason)
    if selected == "file":
        return FileSource(layout)
    return MockSource(layout)


__all__ = [
    "BaseSource",
    "FileSource",
    "MockSource",
    "VisionSource",
    "build_source",
]
