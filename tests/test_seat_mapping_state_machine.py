"""算法 B 的基础回归测试（可直接放进当前 PR）。

覆盖三条 reviewer 要求：
1. ``SeatStateTracker.reset()`` 保留已配置座位并恢复初始状态；
2. 基本座位映射（多边形命中 + 距离兜底）；
3. 状态机正常占用与释放（旧版兼容接口 + 增强接口）。

只依赖 numpy，不依赖 OpenCV / ultralytics / 合成工具。
"""

from __future__ import annotations

import unittest

from vision.seat_mapping import assign_seats, point_in_polygon
from vision.state_machine import (
    SeatState,
    SeatStateMachine,
    SeatStateTracker,
    StateMachineConfig,
)


class _Match:
    def __init__(self, seat_id: str, track_id: str = "P1", confidence: float = 0.95) -> None:
        self.seat_id = seat_id
        self.track_id = track_id
        self.match_confidence = confidence


class SeatMappingTests(unittest.TestCase):
    def test_assign_seats_hit_and_fallback(self) -> None:
        layout = {
            "seats": [
                {
                    "id": "A1",
                    "polygon": [[0, 0], [10, 0], [10, 10], [0, 10]],
                    "center": [5, 5],
                },
                {
                    "id": "A2",
                    "polygon": [[20, 0], [30, 0], [30, 10], [20, 10]],
                    "center": [25, 5],
                },
            ]
        }
        mapping = assign_seats(
            layout,
            [(1, (5, 5)), (2, (25, 5)), (3, (18, 5))],
            max_distance=8.0,
        )
        self.assertEqual(mapping["A1"], [1])
        self.assertEqual(mapping["A2"], [2, 3])

    def test_assign_seats_empty_input(self) -> None:
        layout = {
            "seats": [
                {"id": "A1", "polygon": [[0, 0], [10, 0], [10, 10], [0, 10]], "center": [5, 5]}
            ]
        }
        self.assertEqual(assign_seats(layout, []), {})

    def test_assign_seats_center_only_falls_back(self) -> None:
        layout = {"seats": [{"id": "A1", "center": [5, 5]}]}
        self.assertEqual(assign_seats(layout, [(1, (5, 100))]), {"A1": [1]})
        self.assertEqual(assign_seats(layout, [(1, (5, 400))], max_distance=10.0), {})

    def test_short_polygon_uses_center_fallback(self) -> None:
        layout = {
            "seats": [
                {
                    "id": "A1",
                    "polygon": [[0, 0], [1, 0]],
                    "center": [5, 5],
                }
            ]
        }
        self.assertEqual(assign_seats(layout, [(1, (5, 100))]), {"A1": [1]})

    def test_point_in_polygon_invalid_returns_false(self) -> None:
        self.assertFalse(point_in_polygon((0, 0), []))
        self.assertFalse(point_in_polygon((0, 0), [[0, 0], [1, 0]]))


class StateMachineCompatibilityTests(unittest.TestCase):
    def test_legacy_confirm_and_release(self) -> None:
        machine = SeatStateMachine(["A1"], confirm_frames=2, release_frames=2)
        states = machine.update({"A1"}, {"A1": 0.9}, ts=1.0)
        self.assertFalse(states["A1"]["occupied"])
        states = machine.update({"A1"}, {"A1": 0.9}, ts=1.1)
        self.assertTrue(states["A1"]["occupied"])
        states = machine.update(set(), {}, ts=1.2)
        self.assertTrue(states["A1"]["occupied"])
        states = machine.update(set(), {}, ts=1.3)
        self.assertFalse(states["A1"]["occupied"])
        self.assertEqual(states["A1"]["confidence"], 0.0)


class StateTrackerTests(unittest.TestCase):
    def _config(self) -> StateMachineConfig:
        return StateMachineConfig(
            enter_hold_s=0.2,
            exit_hold_s=0.2,
            min_dwell_s=0.0,
        )

    def test_occupied_then_released(self) -> None:
        tracker = SeatStateTracker(["A"], self._config())
        for step in range(5):
            tracker.update([_Match("A")], now=step * 0.1)
        self.assertEqual(tracker.state_map()["A"], SeatState.OCCUPIED)
        for step in range(5, 20):
            tracker.update([], now=step * 0.1)
        self.assertEqual(tracker.state_map()["A"], SeatState.EMPTY)

    def test_reset_preserves_seats(self) -> None:
        tracker = SeatStateTracker(["A", "B"], self._config())
        tracker.register("C")
        for step in range(5):
            tracker.update([_Match("A")], now=step * 0.1)
        self.assertEqual(tracker.state_map()["A"], SeatState.OCCUPIED)

        tracker.reset()

        self.assertEqual(set(tracker.seat_ids), {"A", "B", "C"})
        self.assertEqual(tracker.state_map()["A"], SeatState.UNKNOWN)
        self.assertEqual(tracker.state_map()["B"], SeatState.UNKNOWN)
        self.assertEqual(tracker.state_map()["C"], SeatState.UNKNOWN)
        self.assertEqual(len(tracker.events), 0)

    def test_reset_restores_configured_initial_state(self) -> None:
        config = StateMachineConfig(
            initial_state=SeatState.EMPTY,
            enter_hold_s=0.2,
            exit_hold_s=0.2,
            min_dwell_s=0.0,
        )
        tracker = SeatStateTracker(["A"], config)
        self.assertEqual(tracker.state_map()["A"], SeatState.EMPTY)
        for step in range(5):
            tracker.update([_Match("A")], now=step * 0.1)
        self.assertEqual(tracker.state_map()["A"], SeatState.OCCUPIED)
        tracker.reset()
        self.assertEqual(tracker.state_map()["A"], SeatState.EMPTY)


if __name__ == "__main__":
    unittest.main()
