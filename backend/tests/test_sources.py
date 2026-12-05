"""数据源测试：mock 永远可用、file 会说"我过期了"、vision 初始化失败可降级。"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import unittest
import uuid
from pathlib import Path

from backend.app import sources
from backend.app.sources import FileSource, MockSource, VisionSource, build_source

try:  # routes 依赖 fastapi，缺依赖时这组断言跳过
    from backend.app.routes import _is_degraded

    HAS_ROUTES = True
except Exception:  # noqa: BLE001
    HAS_ROUTES = False


def make_layout(seats: int = 4) -> dict:
    items = [
        {"id": f"S{i + 1}", "center": [10.0 * i, 20.0], "polygon": [[0, 0], [5, 0], [5, 5]]}
        for i in range(seats)
    ]
    return {"cameraId": "test-01", "image": {"width": 640, "height": 480}, "seats": items}


class MockSourceTests(unittest.TestCase):
    def test_poll_returns_contract_snapshot(self) -> None:
        source = MockSource(make_layout())
        snapshot = source.poll()
        self.assertEqual(snapshot["stats"]["total"], 4)
        self.assertEqual(len(snapshot["seats"]), 4)
        self.assertEqual(snapshot["source"], "mock")
        self.assertNotIn("version", snapshot)  # 版本号由 store 负责

    def test_status_marks_simulated(self) -> None:
        status = MockSource(make_layout()).status()
        self.assertTrue(status["simulated"])
        self.assertEqual(status["status"], "ok")
        self.assertFalse(status["degraded"])

    def test_fallback_reason_is_visible(self) -> None:
        status = MockSource(make_layout(), reason="vision 初始化失败").status()
        self.assertTrue(status["degraded"])
        self.assertEqual(status["fallbackReason"], "vision 初始化失败")


class FileSourceTests(unittest.TestCase):
    def setUp(self) -> None:
        # 不用 tempfile.TemporaryDirectory：它会把目录权限压到 0o700，
        # 在受限环境（沙箱/域账号）下反而写不进去。
        self.tmpdir = Path(tempfile.gettempdir()) / f"seatest-{uuid.uuid4().hex[:8]}"
        self.tmpdir.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, self.tmpdir, True)
        self.path = self.tmpdir / "state.json"
        self.original = sources.settings.state_file
        sources.settings.state_file = self.path
        self.addCleanup(self._restore)

    def _restore(self) -> None:
        sources.settings.state_file = self.original

    def _write(self, payload: dict, *, age: float = 0.0) -> None:
        self.path.write_text(json.dumps(payload), encoding="utf-8")
        if age:
            stamp = time.time() - age
            os.utime(self.path, (stamp, stamp))

    def test_reads_new_file_once(self) -> None:
        source = FileSource(make_layout())
        self.assertIsNone(source.poll())  # 文件不存在
        self._write({"seats": [{"id": "S1", "occupied": True}], "ts": time.time()})
        first = source.poll()
        assert first is not None
        self.assertEqual(first["source"], "file")
        self.assertEqual(first["cameraId"], "test-01")
        self.assertIsNone(source.poll())  # mtime 没变

    def test_bad_json_is_tolerated(self) -> None:
        source = FileSource(make_layout())
        self.path.write_text("{not json", encoding="utf-8")
        self.assertIsNone(source.poll())
        self.assertEqual(source.errors, 1)
        self.assertIn("cannot read", source.last_error or "")

    def test_unexpected_shape_rejected(self) -> None:
        source = FileSource(make_layout())
        self._write({"seats": "nope"})
        self.assertIsNone(source.poll())
        self.assertEqual(source.errors, 1)

    def test_status_reports_staleness(self) -> None:
        source = FileSource(make_layout())
        self._write({"seats": []}, age=60.0)
        status = source.status()
        self.assertTrue(status["stale"])
        self.assertEqual(status["status"], "stale")
        self.assertGreater(status["fileAgeSeconds"], 30)

    def test_status_missing_file(self) -> None:
        status = FileSource(make_layout()).status()
        self.assertTrue(status["stale"])
        self.assertEqual(status["status"], "missing")


class BuildSourceTests(unittest.TestCase):
    def test_mock_and_file(self) -> None:
        self.assertIsInstance(build_source(make_layout(), kind="mock"), MockSource)
        self.assertIsInstance(build_source(make_layout(), kind="file"), FileSource)

    def test_vision_failure_falls_back_to_mock(self) -> None:
        original = sources.VisionSource

        def boom(layout):  # noqa: ANN001, ARG001
            raise RuntimeError("no opencv")

        sources.VisionSource = boom
        self.addCleanup(setattr, sources, "VisionSource", original)

        source = build_source(make_layout(), kind="vision")
        self.assertIsInstance(source, MockSource)
        status = source.status()
        self.assertTrue(status["degraded"])
        self.assertIn("no opencv", status["fallbackReason"])

    def test_vision_failure_raises_when_fallback_disabled(self) -> None:
        original = sources.VisionSource
        original_flag = sources.settings.allow_mock_fallback

        def boom(layout):  # noqa: ANN001, ARG001
            raise RuntimeError("no opencv")

        sources.VisionSource = boom
        sources.settings.allow_mock_fallback = False
        self.addCleanup(setattr, sources, "VisionSource", original)
        self.addCleanup(setattr, sources.settings, "allow_mock_fallback", original_flag)

        with self.assertRaises(RuntimeError):
            build_source(make_layout(), kind="vision")

    def test_unknown_kind_defaults_to_mock(self) -> None:
        self.assertIsInstance(build_source(make_layout(), kind="weird"), MockSource)

    def test_vision_source_wires_worker(self) -> None:
        created = {}
        original_worker = sources.VisionSource.__init__

        def fake_init(self, layout):  # noqa: ANN001
            created["layout"] = layout
            self.layout = layout
            self.snapshots = 0
            self._last_ts = 0.0
            self.worker = _FakeWorker()

        sources.VisionSource.__init__ = fake_init
        self.addCleanup(setattr, sources.VisionSource, "__init__", original_worker)

        source = VisionSource(make_layout())
        self.assertEqual(created["layout"]["cameraId"], "test-01")
        self.assertEqual(source.status()["name"], "vision")


class _FakeWorker:
    def status(self) -> dict:
        return {"state": "running", "stale": False, "degraded": False, "detector": "mock"}

    def latest(self):
        return {"ts": time.time(), "states": {"S1": {"occupied": True, "confidence": 0.9, "since": 0.0}}}

    def stop(self) -> None:
        return None


class _NoFrameWorker:
    """冒充"启动后一帧都没收到"的看门狗。"""

    def status(self) -> dict:
        return {
            "state": "running",
            "stale": True,
            "degraded": False,
            "detector": "mock",
            "waitingFirstFrame": True,
        }

    def latest(self):
        return None

    def stop(self) -> None:
        return None


@unittest.skipUnless(HAS_ROUTES, "fastapi 未安装")
class VisionStatusTests(unittest.TestCase):
    """评审 PR #7 第 3 条：看门狗的 stale 要能一路传到 /api/health 与 /api/source。"""

    def test_stale_is_surfaced_as_degraded(self) -> None:
        source = VisionSource.__new__(VisionSource)
        source.layout = make_layout()
        source.worker = _NoFrameWorker()
        source.snapshots = 0
        source._last_ts = 0.0

        data = source.status()
        self.assertEqual(data["status"], "stale")
        self.assertTrue(data["stale"])
        self.assertTrue(data["waitingFirstFrame"])
        # routes 的 _is_degraded 就是 health 与 source 两个接口的判定口径
        self.assertTrue(_is_degraded(data))


if __name__ == "__main__":
    unittest.main()
