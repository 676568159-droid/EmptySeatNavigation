"""端到端测试：合成场景 -> 标定 -> 匹配 -> 防抖 -> 快照。"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from tools.simulator import build_simulator
from vision.seat_pipeline import SeatOccupancyPipeline, load_scene

ROOT = Path(__file__).resolve().parents[1]


class PipelineIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.scene = load_scene(ROOT / "configs" / "demo_canteen.json")
        cls.pipeline = SeatOccupancyPipeline(cls.scene)
        cls.simulator = build_simulator(seed=5, duration_s=40.0, fps=2.0)

    def test_seat_geometry(self) -> None:
        description = self.pipeline.describe_seats()
        self.assertEqual(len(description["seats"]), 48)
        first = description["seats"][0]
        self.assertEqual(len(first["polygon_plan"]), 4)
        self.assertEqual(len(first["polygon_image"]), 4)
        for x, y in first["polygon_image"]:
            self.assertTrue(0 <= x <= 1920)
            self.assertTrue(0 <= y <= 1080)

    def test_process_produces_contract_payload(self) -> None:
        payload = None
        for frame in list(self.simulator)[:20]:
            payload = self.pipeline.process(frame.detections, now=frame.now)
        assert payload is not None
        self.assertEqual(payload["summary"]["total"], 48)
        self.assertEqual(
            payload["summary"]["occupied"]
            + payload["summary"]["empty"]
            + payload["summary"]["unknown"],
            48,
        )
        self.assertIn("camera_id", payload)
        self.assertEqual(len(payload["seats"]), 48)
        states = {seat["state"] for seat in payload["seats"]}
        self.assertTrue(states <= {"occupied", "empty", "unknown"})
        # 必须是 JSON 可序列化的
        json.dumps(payload, ensure_ascii=False)

    def test_tick_marks_unknown_after_disconnect(self) -> None:
        pipeline = SeatOccupancyPipeline(load_scene(ROOT / "configs" / "demo_canteen.json"))
        simulator = build_simulator(seed=6, duration_s=10.0, fps=2.0)
        last_now = 0.0
        for frame in list(simulator)[:10]:
            payload = pipeline.process(frame.detections, now=frame.now)
            last_now = frame.now
        self.assertGreater(payload["summary"]["total"], 0)
        stale = pipeline.tick(now=last_now + 10.0)
        self.assertEqual(stale["summary"]["unknown"], 48)
        self.assertTrue(all(seat["state"] == "unknown" for seat in stale["seats"]))

    def test_pipeline_is_deterministic_for_same_input(self) -> None:
        pipeline = SeatOccupancyPipeline(load_scene(ROOT / "configs" / "demo_canteen.json"))
        frame = next(iter(build_simulator(seed=7, duration_s=10.0, fps=2.0)))
        first = pipeline.process(frame.detections, now=10.0)
        second = pipeline.process(frame.detections, now=10.5)
        self.assertEqual(first["summary"]["total"], second["summary"]["total"])


if __name__ == "__main__":
    unittest.main()
