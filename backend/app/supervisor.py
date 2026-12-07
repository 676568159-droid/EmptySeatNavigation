"""进程内推理服务封装：把视觉流水线关进一个「可重启的盒子」。

职责（成员5）：
- 只在自己的守护线程里跑视觉，异常绝不冒到事件循环；
- 崩溃/断流按指数退避重启，重启次数与最后一次错误都可观测；
- 画面停了要说实话：``latest()`` 还是旧快照时，``status()['stale']=True``，
  后端据此标记 ``degraded``，前端和答辩时才知道"这不是实时数据"；
- 没有 opencv/没有摄像头时，明确进入 ``mock`` 模式而不是假装在推理。

视觉组（成员2/3）的接口保持零改动：只用 ``CanteenPipeline.process_frame()``
和 ``latest()``，不用它自带的 ``start()`` 线程。
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from .capture import VideoCaptureLoop, describe_source
from .metrics import metrics

log = logging.getLogger("seat.worker")


class InferenceWorker:
    """视觉推理工作线程 + 看门狗。"""

    def __init__(
        self,
        layout: dict,
        *,
        video_source: Any = 0,
        fps: float = 5.0,
        detector_kind: str = "auto",
        model: str = "yolov8n.pt",
        backend: str = "auto",
        loop_file: bool = True,
        open_timeout_ms: int = 8000,
        read_timeout_ms: int = 8000,
        buffer_size: int = 2,
        stale_after: float = 5.0,
        restart_backoff: float = 1.0,
        backoff_max: float = 30.0,
        pipeline_factory: Callable[..., Any] | None = None,
        capture_factory: Callable[..., Any] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.layout = layout
        self.video_source = video_source
        self.fps = max(0.2, float(fps))
        self.detector_kind = detector_kind
        self.model = model
        self.backend = backend
        self.loop_file = loop_file
        self.open_timeout_ms = open_timeout_ms
        self.read_timeout_ms = read_timeout_ms
        self.buffer_size = buffer_size
        self.stale_after = float(stale_after)
        self.restart_backoff = float(restart_backoff)
        self.backoff_max = float(backoff_max)

        self._pipeline_factory = pipeline_factory
        self._capture_factory = capture_factory
        self._sleep = sleep
        self._clock = clock

        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._pipeline: Any = None
        self._capture: Any = None
        self.detector_name = "unknown"
        self.state = "idle"
        self.degraded = False
        self.reason: str | None = None
        self.last_error: str | None = None
        self.last_error_at: float | None = None
        self.restarts = 0
        self.start_count = 0
        self.started_at: float | None = None
        self.last_frame_at: float | None = None

    # -- 生命周期 -----------------------------------------------------
    def start(self) -> "InferenceWorker":
        if self._thread and self._thread.is_alive():
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="seat-inference", daemon=True)
        self._thread.start()
        return self

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=timeout)
        with self._lock:
            pipeline = self._pipeline
        if pipeline is not None:
            stop = getattr(pipeline, "stop", None)
            if callable(stop):
                try:
                    stop()
                except Exception:  # noqa: BLE001
                    log.exception("pipeline stop failed")
        self.state = "stopped"

    @property
    def alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    # -- 数据 ---------------------------------------------------------
    def latest(self) -> dict | None:
        with self._lock:
            pipeline = self._pipeline
        if pipeline is None:
            return None
        try:
            raw = pipeline.latest()
        except Exception as exc:  # noqa: BLE001
            self._fail("latest() failed", exc)
            return None
        if raw:
            self.last_frame_at = float(raw.get("ts") or self._clock())
            metrics.gauge("vision_last_frame_age_ms", 0.0)
        return raw

    def status(self) -> dict:
        now = self._clock()
        with self._lock:
            capture = self._capture
            pipeline = self._pipeline
        waiting_first_frame = self.last_frame_at is None and self.started_at is not None
        if self.last_frame_at is not None:
            age = max(0.0, now - self.last_frame_at)
        elif waiting_first_frame and self.state == "running":
            # 启动后一直没等到首帧：按"距离启动"计时，否则断流 / 摄像机没画面
            # 时永远算不出 stale（评审 PR #7 第 3 条）
            age = max(0.0, now - self.started_at)
        else:
            age = None
        stale = bool(age is not None and age > self.stale_after)
        if age is not None:
            metrics.gauge("vision_last_frame_age_ms", age * 1000.0)
        metrics.gauge("vision_restarts", self.restarts)
        data = {
            "kind": "vision-worker",
            "state": self.state,
            "alive": self.alive,
            "degraded": self.degraded,
            "reason": self.reason,
            "detector": self.detector_name,
            "fpsTarget": self.fps,
            "restarts": self.restarts,
            "startCount": self.start_count,
            "lastError": self.last_error,
            "lastErrorAgeSeconds": (
                round(now - self.last_error_at, 1) if self.last_error_at else None
            ),
            "frameAgeSeconds": round(age, 2) if age is not None else None,
            "waitingFirstFrame": bool(waiting_first_frame),
            "stale": stale,
            "staleAfterSeconds": self.stale_after,
            "source": describe_source(self.video_source),
            "pipelineReady": pipeline is not None,
        }
        if capture is not None:
            try:
                data["capture"] = capture.stats_snapshot()
            except Exception:  # noqa: BLE001
                data["capture"] = None
        return data

    # -- 内部：线程主循环 --------------------------------------------
    def _run(self) -> None:
        attempt = 0
        while not self._stop.is_set():
            try:
                self._run_once()
                attempt = 0
            except Exception as exc:  # noqa: BLE001 - 任何异常都只重启，不上升
                attempt += 1
                self.restarts += 1
                metrics.inc("vision_restarts_total")
                self._fail("inference loop crashed", exc)
                delay = min(self.backoff_max, self.restart_backoff * (2 ** (attempt - 1)))
                log.warning("restarting inference in %.1fs (attempt %d)", delay, attempt)
                self._sleep(delay)

    def _run_once(self) -> None:
        # 先复位"本次运行"的降级状态，再建流水线：_make_detector() 降级时
        # 会写 degraded/reason，顺序反了就会把真实降级又覆盖回"正常"
        # （评审 PR #7 第 2 条）
        self.degraded = False
        self.reason = None
        pipeline = self._make_pipeline()
        with self._lock:
            self._pipeline = pipeline
        self.start_count += 1
        self.started_at = self._clock()
        self.last_frame_at = None  # 新一次运行重新等首帧，避免沿用上一轮时间戳
        self.state = "running"
        metrics.inc("vision_start_total")

        cv2_available = self._has_cv2()
        if not cv2_available:
            self.degraded = True
            self.reason = "opencv 未安装，视觉线程退回 MockDetector"
            log.warning("opencv missing: inference runs in mock mode")
            self._run_mock(pipeline)
            return

        capture = self._make_capture(pipeline)
        with self._lock:
            self._capture = capture
        try:
            capture.run(self._stop.is_set)
        finally:
            with self._lock:
                self._capture = None
        if not self._stop.is_set():
            raise RuntimeError("capture loop returned without stop")

    def _has_cv2(self) -> bool:
        if self._capture_factory is not None:
            return True
        try:
            import cv2  # noqa: F401,PLC0415 - 只探测依赖是否存在
        except Exception:  # noqa: BLE001
            return False
        return True

    def _make_pipeline(self) -> Any:
        if self._pipeline_factory is not None:
            return self._pipeline_factory(self.layout)
        from vision.pipeline import CanteenPipeline  # noqa: PLC0415

        detector = self._make_detector()
        return CanteenPipeline(
            self.layout,
            video_source=self.video_source,
            detector=detector,
            fps=self.fps,
        )

    def _make_detector(self) -> Any:
        kind = self.detector_kind
        from vision.detector import MockDetector  # noqa: PLC0415

        if kind == "mock":
            self.detector_name = "mock"
            return MockDetector(self.layout)
        try:
            from vision.detector import YoloDetector  # noqa: PLC0415

            detector = YoloDetector(self.model)
            self.detector_name = "yolo"
            return detector
        except Exception as exc:  # noqa: BLE001 - 缺依赖/缺权重时降级
            self.detector_name = "mock"
            # 两种模式都要如实标记：auto 只是"允许降级"，不代表降级后就是正常状态，
            # 否则模拟数据会被 /api/health 当成实时推理（评审 PR #7 第 2 条）
            self.degraded = True
            if kind == "yolo":
                self.reason = f"YOLO 不可用，已退回 MockDetector: {exc!r}"
            else:
                self.reason = f"YOLO 不可用（auto 模式自动降级），已退回 MockDetector: {exc!r}"
            log.warning(self.reason)
            return MockDetector(self.layout)

    def _make_capture(self, pipeline: Any) -> Any:
        kwargs = {
            "source": self.video_source,
            "fps": self.fps,
            "backend": self.backend,
            "loop_file": self.loop_file,
            "open_timeout_ms": self.open_timeout_ms,
            "read_timeout_ms": self.read_timeout_ms,
            "buffer_size": self.buffer_size,
            "on_frame": pipeline.process_frame,
            "on_reconnect": self._on_reconnect,
            "sleep": self._sleep,
            "clock": self._clock,
            "initial_backoff": self.restart_backoff,
            "max_backoff": self.backoff_max,
        }
        if self._capture_factory is not None:
            return self._capture_factory(**kwargs)
        return VideoCaptureLoop(**kwargs)

    def _on_reconnect(self, reason: str, attempt: int) -> None:
        self.last_error = reason
        self.last_error_at = self._clock()
        metrics.inc("capture_reconnects_total")
        if attempt >= 3:
            self.degraded = True
            self.reason = f"视频源连续重连失败（第 {attempt} 次）：{reason}"

    def _run_mock(self, pipeline: Any) -> None:
        interval = 1.0 / self.fps
        while not self._stop.is_set():
            start = self._clock()
            try:
                pipeline.process_frame(None)
            except Exception as exc:  # noqa: BLE001
                self._fail("mock frame failed", exc)
            delay = interval - (self._clock() - start)
            if delay > 0:
                self._sleep(delay)

    def _fail(self, message: str, exc: BaseException) -> None:
        self.last_error = f"{message}: {exc!r}"
        self.last_error_at = self._clock()
        self.state = "degraded"
        self.degraded = True
        self.reason = self.last_error
        metrics.inc("vision_errors_total")
        log.error("%s: %r", message, exc)


__all__ = ["InferenceWorker"]
