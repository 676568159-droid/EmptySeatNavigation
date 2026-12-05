"""视频流接入层：打开摄像头/RTSP/文件，按帧率取帧，断了自动重连。

这一层存在的理由（成员5）：``vision/pipeline.py`` 自带的实时循环在打不开
摄像头时会**静默退回 MockDetector**，而且断流后只 sleep 1s 就重开，缺少
退避、超时和可观测性——现场一断网，后端就再也不知道自己拿的是假数据。

这里把「取帧」从视觉流水线里拿出来，只做三件事：
    1. 打开视频源（带 FFMPEG 超时参数，避免 RTSP 卡死整个线程）；
    2. 按目标帧率把帧交给回调（``CanteenPipeline.process_frame``）；
    3. 打开失败/读到流尾时按指数退避重连，并把状态暴露给 ``/api/source``。
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger("seat.capture")

_BACKEND_CONST = {
    "any": "CAP_ANY",
    "ffmpeg": "CAP_FFMPEG",
    "gstreamer": "CAP_GSTREAMER",
    "dshow": "CAP_DSHOW",
    "msmf": "CAP_MSMF",
}

_STREAM_PREFIXES = (
    "rtsp://",
    "rtmp://",
    "http://",
    "https://",
    "udp://",
    "tcp://",
    "rtp://",
)


def is_stream_url(source: Any) -> bool:
    return isinstance(source, str) and source.strip().lower().startswith(_STREAM_PREFIXES)


def is_file_source(source: Any) -> bool:
    """看起来像本地文件（可以循环播放，也值得 loop）。"""
    if isinstance(source, int):
        return False
    if is_stream_url(source):
        return False
    text = str(source).strip()
    if text.isdigit():
        return False
    return True


class CaptureStats:
    """取帧层的计数器，供 ``/api/source`` 展示。"""

    def __init__(self) -> None:
        self.opens = 0
        self.reconnects = 0
        self.frames = 0
        self.read_errors = 0
        self.open_errors = 0
        self.loops = 0
        self.last_error: str | None = None
        self.last_frame_at: float = 0.0
        self.opened_at: float = 0.0
        self.backend: str = "none"
        self.resolution: str | None = None
        self.started_at: float = time.time()

    def error(self, message: str) -> None:
        self.last_error = message
        self.read_errors += 1

    def snapshot(self, now: float | None = None) -> dict:
        clock = time.time() if now is None else now
        elapsed = max(1e-6, clock - self.started_at)
        return {
            "opens": self.opens,
            "reconnects": self.reconnects,
            "frames": self.frames,
            "fps": round(self.frames / elapsed, 2),
            "readErrors": self.read_errors,
            "openErrors": self.open_errors,
            "loops": self.loops,
            "backend": self.backend,
            "resolution": self.resolution,
            "lastError": self.last_error,
            "lastFrameAgeMs": (
                round((clock - self.last_frame_at) * 1000.0, 1) if self.last_frame_at else None
            ),
        }


class VideoCaptureLoop:
    """阻塞式取帧循环，跑在视觉工作线程里。"""

    def __init__(
        self,
        source: Any,
        *,
        fps: float = 5.0,
        backend: str = "auto",
        loop_file: bool = True,
        open_timeout_ms: int = 8000,
        read_timeout_ms: int = 8000,
        buffer_size: int = 2,
        on_frame: Callable[[Any], None],
        on_reconnect: Callable[[str, int], None] | None = None,
        cv2_module: Any = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
        max_backoff: float = 30.0,
        initial_backoff: float = 1.0,
        max_reconnects: int | None = None,
    ) -> None:
        self.source = source
        self.fps = max(0.2, float(fps))
        self.backend = backend
        self.loop_file = loop_file
        self.open_timeout_ms = int(open_timeout_ms)
        self.read_timeout_ms = int(read_timeout_ms)
        self.buffer_size = int(buffer_size)
        self.on_frame = on_frame
        self.on_reconnect = on_reconnect
        self._cv2 = cv2_module
        self._sleep = sleep
        self._clock = clock
        self.max_backoff = float(max_backoff)
        self.initial_backoff = float(initial_backoff)
        self.max_reconnects = max_reconnects
        self.stats = CaptureStats()
        self.stop_requested = False
        self._backoff = self.initial_backoff

    # -- cv2 访问（延迟导入，后端没有 opencv 也能 import 本模块） ------
    @property
    def cv2(self) -> Any:
        if self._cv2 is None:
            import cv2  # noqa: PLC0415 - 延迟导入，缺依赖时由调用方兜底

            self._cv2 = cv2
        return self._cv2

    def _backend_flag(self) -> int:
        cv2 = self.cv2
        name = _BACKEND_CONST.get(self.backend, "CAP_ANY")
        return int(getattr(cv2, name, 0))

    def _open(self) -> Any | None:
        cv2 = self.cv2
        cap = cv2.VideoCapture(self.source, self._backend_flag())
        try:
            cap.set(cv2.CAP_PROP_BUFFERSIZE, self.buffer_size)
        except Exception:  # noqa: BLE001 - 后端不支持就跳过
            pass
        for prop_name, value in (
            ("CAP_PROP_OPEN_TIMEOUT_MSEC", self.open_timeout_ms),
            ("CAP_PROP_READ_TIMEOUT_MSEC", self.read_timeout_ms),
        ):
            prop = getattr(cv2, prop_name, None)
            if prop is None:
                continue
            try:
                cap.set(prop, value)
            except Exception:  # noqa: BLE001
                pass
        if not cap.isOpened():
            try:
                cap.release()
            except Exception:  # noqa: BLE001
                pass
            return None
        self.stats.opens += 1
        self.stats.opened_at = self._clock()
        self.stats.backend = self.backend
        try:
            width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            if width > 0 and height > 0:
                self.stats.resolution = f"{width}x{height}"
        except Exception:  # noqa: BLE001
            pass
        self._backoff = self.initial_backoff
        return cap

    def _reopen(self, reason: str, attempt: int) -> None:
        self.stats.reconnects += 1
        self.stats.error(reason)
        if self.on_reconnect is not None:
            try:
                self.on_reconnect(reason, attempt)
            except Exception:  # noqa: BLE001 - 回调不该影响取帧
                log.exception("on_reconnect callback failed")

    # -- 主循环 -------------------------------------------------------
    def run(self, should_stop: Callable[[], bool] | None = None) -> dict:
        stop = should_stop or (lambda: self.stop_requested)
        interval = 1.0 / self.fps
        deadline = self._clock()
        attempt = 0

        while not stop():
            cap = self._open()
            if cap is None:
                attempt += 1
                self.stats.open_errors += 1
                self._reopen(f"cannot open video source {self.source!r}", attempt)
                if self.max_reconnects is not None and attempt >= self.max_reconnects:
                    log.error("giving up after %d open attempts", attempt)
                    break
                self._wait_backoff(attempt, stop)
                continue

            log.info("capture opened: source=%r backend=%s", self.source, self.backend)
            attempt = 0
            try:
                while not stop():
                    ok, frame = cap.read()
                    if not ok:
                        self.stats.read_errors += 1
                        if is_file_source(self.source) and self.loop_file:
                            self.stats.loops += 1
                            self.stats.last_error = "end of file, looping"
                            break
                        attempt += 1
                        self._reopen("frame read failed / stream ended", attempt)
                        if self.max_reconnects is not None and attempt >= self.max_reconnects:
                            return self.stats.snapshot()
                        self._wait_backoff(attempt, stop)
                        break
                    self.stats.frames += 1
                    self.stats.last_frame_at = self._clock()
                    try:
                        self.on_frame(frame)
                    except Exception as exc:  # noqa: BLE001 - 单帧异常不该中断取帧
                        self.stats.error(f"frame handler failed: {exc!r}")
                        log.exception("frame handler failed")

                    deadline += interval
                    delay = deadline - self._clock()
                    if delay > 0:
                        self._sleep(delay)
                    elif delay < -interval * 5:  # 落后太多就重新对齐，避免追赶风暴
                        deadline = self._clock()
            finally:
                try:
                    cap.release()
                except Exception:  # noqa: BLE001
                    pass

        return self.stats.snapshot()

    def _wait_backoff(self, attempt: int, stop: Callable[[], bool]) -> None:
        delay = min(self.max_backoff, self.initial_backoff * (2 ** max(0, attempt - 1)))
        log.warning("capture retry in %.1fs (attempt %d)", delay, attempt)
        slept = 0.0
        while slept < delay and not stop():
            step = min(0.1, delay - slept)
            self._sleep(step)
            slept += step

    def stats_snapshot(self) -> dict:
        return self.stats.snapshot(self._clock())


def describe_source(source: Any) -> dict:
    """给日志/接口用的数据源描述，不泄露凭据（RTSP 里的 user:pass 打码）。"""
    text = str(source)
    lowered = text.lower()
    for prefix in _STREAM_PREFIXES:
        if lowered.startswith(prefix):
            rest = text[len(prefix):]
            if "@" in rest:
                host = rest.split("@", 1)[1]
                return {"kind": "stream", "url": f"{prefix}***@{host}"}
            return {"kind": "stream", "url": text}
    if isinstance(source, int) or text.isdigit():
        return {"kind": "camera", "index": int(source) if isinstance(source, int) else int(text)}
    return {"kind": "file", "path": str(Path(text))}


__all__ = [
    "CaptureStats",
    "VideoCaptureLoop",
    "describe_source",
    "is_file_source",
    "is_stream_url",
]
