"""验证对成员 2 的 ``vision/pipeline.py`` 的零改动兼容性。

不依赖 opencv / ultralytics，只复现 pipeline 的两处调用：
1. ``assign_seats(layout, points)`` -> ``{seat_id: [track_id]}``
2. ``SeatStateMachine(seat_ids, confirm_frames, release_frames)``

兼容性已在真实仓库的 ``vision/pipeline.py + MockDetector`` 上跑过 20 帧；
这里固化成单元测试，防止后续改动破坏契约。
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from vision.seat_mapping import assign_seats
from vision.state_machine import SeatStateMachine

ROOT = Path(__file__).resolve().parents[1]


class UpstreamPipelineCompatibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.layout = json.loads(
            (ROOT / "config" / "seats.json").read_text(encoding="utf-8-sig")
        )
        cls.seat_ids = [seat["id"] for seat in cls.layout["seats"]]

    def test_assign_seats_signature_and_shape(self) -> None:
        points = [
            (1, tuple(self.layout["seats"][0]["center"])),
            (2, tuple(self.layout["seats"][1]["center"])),
        ]
        mapping = assign_seats(self.layout, points)
        self.assertIsInstance(mapping, dict)
        self.assertEqual(mapping[self.layout["seats"][0]["id"]], [1])
        self.assertEqual(mapping[self.layout["seats"][1]["id"]], [2])

    def test_assign_seats_fallback_threshold(self) -> None:
        layout = {
            "seats": [
                {
                    "id": "S1",
                    "polygon": [[0, 0], [10, 0], [10, 10], [0, 10]],
                    "center": [5, 5],
                }
            ]
        }
        # 座位外、但在 150 px 兜底门限内
        mapping = assign_seats(layout, [(9, (5, 120))])
        self.assertIn("S1", mapping)
        # 超过门限
        too_far = assign_seats(layout, [(9, (5, 400))], max_distance=10.0)
        self.assertNotIn("S1", too_far)

    def test_state_machine_old_contract(self) -> None:
        machine = SeatStateMachine(self.seat_ids, confirm_frames=3, release_frames=3)
        occupied = {self.seat_ids[0]}
        confidences = {self.seat_ids[0]: 0.93}
        for frame in range(3):
            states = machine.update(occupied, confidences, ts=1764384000.0 + frame * 0.2)
        self.assertTrue(states[self.seat_ids[0]]["occupied"])
        self.assertEqual(states[self.seat_ids[0]]["confidence"], 0.93)
        self.assertEqual(
            set(states[self.seat_ids[0]]), {"occupied", "confidence", "since"}
        )
        self.assertEqual(len(states), len(self.seat_ids))

    def test_import_paths_are_shared(self) -> None:
        from state_machine import SeatStateTracker as RootTracker
        from vision.state_machine import SeatStateTracker as VisionTracker

        self.assertIs(RootTracker, VisionTracker)


if __name__ == "__main__":
    unittest.main()
