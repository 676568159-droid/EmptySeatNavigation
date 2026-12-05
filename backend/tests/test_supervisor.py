"""推理看门狗测试：启动、崩溃重启、断流标记 stale。"""

from __future__ import annotations

import time
import unittest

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


if __name__ == "__main__":
    unittest.main()
