"""推理看门狗测试：启动、崩溃重启、断流标记 stale。"""

from __future__ import annotations

import sys
import time
import types
import unittest
from unittest import mock

from backend.app.supervisor import InferenceWorker
from backend.tests.helpers import BlockingCapture, FakePipeline

LAYOUT = {
    "cameraId": "test-01",
    "image": {"width": 640, "height": 480},
    "seats": [{"id": "S1", "center": [10, 10], "polygon": [[0, 0], [10, 0], [10, 10]]}],
}


def wait_until(predicate, timeout: float = 2.0, interval: float = 0.01) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


class WorkerTests(unittest.TestCase):
    def _worker(self, factory=None, capture_factory=None, **kwargs):
        worker = InferenceWorker(
            LAYOUT,
            video_source="rtsp://cam/live",
            fps=50.0,
            restart_backoff=0.01,
            backoff_max=0.05,
            pipeline_factory=factory or (lambda layout: FakePipeline()),
            capture_factory=capture_factory or (lambda **kw: BlockingCapture(**kw)),
            **kwargs,
        )
        self.addCleanup(worker.stop, 0.5)
        return worker

    def test_starts_and_publishes_frames(self) -> None:
        worker = self._worker().start()
        self.assertTrue(wait_until(lambda: worker.latest() is not None))
        status = worker.status()
        self.assertEqual(status["state"], "running")
        self.assertTrue(status["alive"])
        self.assertFalse(status["stale"])
        self.assertEqual(status["detector"], "unknown")  # 注入了假流水线，没走检测器
        self.assertIn("capture", status)

    def test_crash_restarts_with_backoff(self) -> None:
        calls = {"count": 0}

        def factory(layout):  # noqa: ANN001, ARG001
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("boom")
            return FakePipeline()

        worker = self._worker(factory=factory)
        worker.start()
        self.assertTrue(wait_until(lambda: calls["count"] >= 2, timeout=3.0))
        self.assertGreaterEqual(worker.restarts, 1)
        self.assertIsNotNone(worker.last_error)
        self.assertTrue(wait_until(lambda: worker.latest() is not None))
        # 重启成功后应恢复为 running（degraded 反映"当前"而不是"曾经"）
        self.assertTrue(wait_until(lambda: worker.status()["state"] == "running"))

    def test_stale_when_frames_stop(self) -> None:
        old = time.time() - 30.0
        worker = self._worker(
            factory=lambda layout: FakePipeline(ts_getter=lambda: old),  # noqa: ARG005
            stale_after=1.0,
        ).start()
        self.assertTrue(wait_until(lambda: worker.latest() is not None))
        status = worker.status()
        self.assertTrue(status["stale"])
        self.assertGreaterEqual(status["frameAgeSeconds"], 1.0)

    def test_stop_is_clean(self) -> None:
        pipeline = FakePipeline()
        worker = self._worker(factory=lambda layout: pipeline).start()  # noqa: ARG005
        self.assertTrue(wait_until(lambda: worker.latest() is not None))
        worker.stop(timeout=2.0)
        self.assertFalse(worker.alive)
        self.assertEqual(worker.state, "stopped")
        self.assertTrue(pipeline.stopped)

    def test_mock_mode_without_opencv(self) -> None:
        worker = self._worker()
        worker._has_cv2 = lambda: False  # noqa: SLF001 - 模拟没装 opencv
        worker.start()
        self.assertTrue(wait_until(lambda: worker.latest() is not None))
        status = worker.status()
        self.assertTrue(status["degraded"])
        self.assertIn("opencv", status["reason"])


class _StubDetector:
    """冒充 MockDetector：这里只关心降级标记，不关心检测结果。"""

    def __init__(self, layout) -> None:  # noqa: ARG002
        self.layout = layout


class _PipelineAdapter(FakePipeline):
    """冒充 CanteenPipeline：接住 supervisor 传进来的关键字参数。"""

    def __init__(self, layout=None, video_source=None, detector=None, fps=None) -> None:  # noqa: ARG002
        super().__init__()


def _fake_vision(yolo_error: Exception) -> dict:
    """把 vision 包换成本地假实现，避免测试依赖 ultralytics/权重。"""
    detector_module = types.ModuleType("vision.detector")
    detector_module.MockDetector = _StubDetector

    def _yolo(model):  # noqa: ANN001, ARG001
        raise yolo_error

    detector_module.YoloDetector = _yolo
    pipeline_module = types.ModuleType("vision.pipeline")
    pipeline_module.CanteenPipeline = _PipelineAdapter
    vision_module = types.ModuleType("vision")
    vision_module.detector = detector_module
    vision_module.pipeline = pipeline_module
    return {
        "vision": vision_module,
        "vision.detector": detector_module,
        "vision.pipeline": pipeline_module,
    }


class DetectorFallbackTests(unittest.TestCase):
    """评审 PR #7 第 2 条：检测器已经降级，不能被 _run_once 覆盖回"正常"。"""

    def _status_after_start(self, kind: str) -> dict:
        worker = InferenceWorker(
            LAYOUT,
            video_source="rtsp://cam/live",
            fps=50.0,
            detector_kind=kind,
            restart_backoff=0.01,
            backoff_max=0.05,
            capture_factory=lambda **kw: BlockingCapture(**kw),
        )
        self.addCleanup(worker.stop, 0.5)
        with mock.patch.dict(sys.modules, _fake_vision(RuntimeError("no weights"))):
            worker.start()
            self.assertTrue(wait_until(lambda: worker.status()["state"] == "running"))
            return worker.status()

    def test_yolo_mode_keeps_degraded_state(self) -> None:
        status = self._status_after_start("yolo")
        self.assertEqual(status["detector"], "mock")
        self.assertTrue(status["degraded"])
        self.assertIn("YOLO", status["reason"] or "")

    def test_auto_mode_also_reports_degraded(self) -> None:
        status = self._status_after_start("auto")
        self.assertEqual(status["detector"], "mock")
        self.assertTrue(status["degraded"])
        self.assertIn("YOLO", status["reason"] or "")


class NoFirstFrameTests(unittest.TestCase):
    """评审 PR #7 第 3 条：启动后一直没收到首帧，也要按超时标 stale。"""

    def test_stale_when_first_frame_never_arrives(self) -> None:
        worker = InferenceWorker(
            LAYOUT,
            video_source="rtsp://cam/live",
            fps=50.0,
            stale_after=0.2,
            restart_backoff=0.01,
            backoff_max=0.05,
            pipeline_factory=lambda layout: FakePipeline(),  # noqa: ARG005
            # 假的取帧循环：跑得动，但一帧都不交给流水线
            capture_factory=lambda **kw: BlockingCapture(**{**kw, "on_frame": None}),
        )
        self.addCleanup(worker.stop, 0.5)
        worker.start()
        self.assertTrue(wait_until(lambda: worker.status()["state"] == "running"))
        self.assertIsNone(worker.last_frame_at)
        self.assertTrue(wait_until(lambda: worker.status()["stale"], timeout=3.0))
        status = worker.status()
        self.assertTrue(status["waitingFirstFrame"])
        self.assertGreaterEqual(status["frameAgeSeconds"], 0.2)
        self.assertEqual(status["state"], "running")  # 线程还活着，只是没画面

    def test_not_stale_before_timeout(self) -> None:
        worker = InferenceWorker(
            LAYOUT,
            video_source="rtsp://cam/live",
            fps=50.0,
            stale_after=30.0,
            pipeline_factory=lambda layout: FakePipeline(),  # noqa: ARG005
            capture_factory=lambda **kw: BlockingCapture(**{**kw, "on_frame": None}),
        )
        self.addCleanup(worker.stop, 0.5)
        worker.start()
        self.assertTrue(wait_until(lambda: worker.status()["state"] == "running"))
        self.assertFalse(worker.status()["stale"])


if __name__ == "__main__":
    unittest.main()
