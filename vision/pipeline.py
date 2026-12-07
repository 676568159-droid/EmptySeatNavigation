"""视觉流水线：视频帧 → 检测 → 跟踪 → 座位归属 → 状态机 → 原始状态。

注意：本模块只输出「原始座位状态」，组装成 API 契约是后端的事，
这样视觉组和后端组可以各自独立开发。
"""

from __future__ import annotations

import logging
import threading
import time

from scripts.redact import mask_source

from .detector import BaseDetector, MockDetector
from .seat_mapping import assign_seats
from .state_machine import SeatStateMachine
from .tracker import IoUTracker

log = logging.getLogger("seat.vision")


class CanteenPipeline:
    def __init__(
        self,
        layout: dict,
        video_source: str | int = 0,
        detector: BaseDetector | None = None,
        fps: float = 5.0,
        confirm_frames: int = 3,
        release_frames: int = 3,
    ) -> None:
        self.layout = layout
        self.video_source = video_source
        self.detector = detector or MockDetector(layout)
        self.fps = max(0.5, float(fps))
        self.tracker = IoUTracker()
        self.machine = SeatStateMachine(
            [s["id"] for s in layout.get("seats", [])],
            confirm_frames=confirm_frames,
            release_frames=release_frames,
        )
        self._latest: dict | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---------- 单帧处理（供离线脚本复用） ----------
    def process_frame(self, frame=None) -> dict:  # noqa: ANN001
        dets = self.detector.detect(frame)
        tracks = self.tracker.update(dets)
        points = [(t.id, t.det.foot) for t in tracks]
        mapping = assign_seats(self.layout, points)

        occupied_ids = {sid for sid, ids in mapping.items() if ids}
        confidences: dict[str, float] = {}
        for sid, ids in mapping.items():
            scores = [t.det.score for t in tracks if t.id in ids]
            confidences[sid] = max(scores) if scores else 0.0

        now = time.time()
        states = self.machine.update(occupied_ids, confidences, ts=now)
        snapshot = {"ts": now, "states": states, "people": len(tracks)}
        with self._lock:
            self._latest = snapshot
        return snapshot

    def latest(self) -> dict | None:
        with self._lock:
            return self._latest

    # ---------- 实时线程 ----------
    def start(self) -> "CanteenPipeline":
        if self._thread and self._thread.is_alive():
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="seat-vision", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)

    def _run(self) -> None:
        try:
            import cv2  # noqa: F401
        except ImportError:
            log.warning("opencv not installed; vision thread runs in mock mode")
            self._run_mock()
            return

        cap = cv2.VideoCapture(self.video_source)
        if not cap.isOpened():
            log.error("cannot open video source %s", mask_source(self.video_source))
            self._run_mock()
            return

        interval = 1.0 / self.fps
        log.info(
            "vision started: source=%s fps=%.1f",
            mask_source(self.video_source),
            self.fps,
        )
        try:
            while not self._stop.is_set():
                t0 = time.time()
                ok, frame = cap.read()
                if not ok:
                    log.warning("video source ended, restarting capture")
                    cap.release()
                    time.sleep(1.0)
                    cap = cv2.VideoCapture(self.video_source)
                    continue
                self.process_frame(frame)
                delay = interval - (time.time() - t0)
                if delay > 0:
                    time.sleep(delay)
        finally:
            cap.release()

    def _run_mock(self) -> None:
        interval = 1.0 / self.fps
        while not self._stop.is_set():
            start = time.time()
            self.process_frame(None)
            delay = interval - (time.time() - start)
            if delay > 0:
                time.sleep(delay)
