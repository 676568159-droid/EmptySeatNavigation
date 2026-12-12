"""状态机与防抖测试，同时覆盖旧版 pipeline 兼容 API。"""

from __future__ import annotations

import unittest

from state_machine import (
    SeatDebouncer,
    SeatState,
    SeatStateMachine,
    SeatStateTracker,
    StateMachineConfig,
)


class DebouncerTests(unittest.TestCase):
    def test_short_blip_does_not_flip(self) -> None:
        machine = SeatDebouncer(
            "S1",
            StateMachineConfig(initial_state=SeatState.EMPTY, enter_hold_s=0.8),
        )
        for step in range(4):  # 0.4 s 的短暂误检
            machine.update(True, 0.95, now=step * 0.1, track_id="P1")
        self.assertEqual(machine.state, SeatState.EMPTY)
        self.assertLess(machine.score, 0.9)

    def test_sustained_occupancy_switches_once(self) -> None:
        machine = SeatDebouncer(
            "S1",
            StateMachineConfig(initial_state=SeatState.EMPTY, enter_hold_s=0.8),
        )
        events = []
        for step in range(20):
            events += machine.update(True, 0.95, now=step * 0.1, track_id="P1")
        self.assertEqual(machine.state, SeatState.OCCUPIED)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].type.value, "seat_occupied")
        self.assertEqual(machine.track_id, "P1")

    def test_single_missing_frame_does_not_vacate(self) -> None:
        machine = SeatDebouncer(
            "S1",
            StateMachineConfig(
                initial_state=SeatState.EMPTY,
                enter_hold_s=0.5,
                exit_hold_s=2.0,
            ),
        )
        for step in range(10):
            machine.update(True, 0.95, now=step * 0.1)
        machine.update(False, 0.9, now=1.1)
        machine.update(True, 0.95, now=1.2)
        self.assertEqual(machine.state, SeatState.OCCUPIED)

    def test_vacate_after_hold(self) -> None:
        machine = SeatDebouncer(
            "S1",
            StateMachineConfig(
                initial_state=SeatState.EMPTY,
                enter_hold_s=0.5,
                exit_hold_s=1.0,
                min_dwell_s=0.0,
            ),
        )
        for step in range(10):
            machine.update(True, 0.95, now=step * 0.1)
        self.assertEqual(machine.state, SeatState.OCCUPIED)
        events = []
        for step in range(10, 35):
            events += machine.update(False, 0.9, now=step * 0.1)
        self.assertEqual(machine.state, SeatState.EMPTY)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].type.value, "seat_vacated")

    def test_stale_marks_unknown(self) -> None:
        machine = SeatDebouncer(
            "S1",
            StateMachineConfig(
                initial_state=SeatState.EMPTY,
                enter_hold_s=0.3,
                stale_after_s=2.0,
                min_dwell_s=0.0,
            ),
        )
        for step in range(6):
            machine.update(True, 1.0, now=step * 0.1)
        self.assertEqual(machine.state, SeatState.OCCUPIED)
        events = machine.tick(3.0)
        self.assertEqual(machine.state, SeatState.UNKNOWN)
        self.assertEqual(events[0].type.value, "seat_stale")

    def test_time_must_be_monotonic(self) -> None:
        machine = SeatDebouncer("S1")
        machine.update(True, 1.0, now=10.0)
        with self.assertRaises(ValueError):
            machine.update(True, 1.0, now=9.0)

    def test_bad_config_rejected(self) -> None:
        with self.assertRaises(ValueError):
            StateMachineConfig(enter_threshold=0.3, exit_threshold=0.6)


class TrackerTests(unittest.TestCase):
    class _Match:
        def __init__(self, seat_id: str, track_id: str, confidence: float = 0.9) -> None:
            self.seat_id = seat_id
            self.track_id = track_id
            self.match_confidence = confidence

    def test_summary_and_events(self) -> None:
        tracker = SeatStateTracker(
            ["A1", "A2"],
            StateMachineConfig(
                enter_hold_s=0.3, exit_hold_s=0.5, min_dwell_s=0.0
            ),
        )
        for step in range(12):
            tracker.update(
                [self._Match("A1", "P1")],
                now=step * 0.1,
            )
        summary = tracker.summary()
        self.assertEqual(summary["total"], 2)
        self.assertEqual(summary["occupied"], 1)
        self.assertEqual(summary["empty"], 1)
        self.assertEqual(tracker.state_map()["A1"], SeatState.OCCUPIED)
        self.assertTrue(any(e.type.value == "seat_occupied" for e in tracker.events))

    def test_observed_subset_does_not_touch_others(self) -> None:
        tracker = SeatStateTracker(
            ["A1", "A2"],
            StateMachineConfig(enter_hold_s=0.3),
        )
        for step in range(8):
            tracker.update(
                [self._Match("A1", "P1")],
                now=step * 0.1,
                observed_seat_ids=["A1"],
            )
        self.assertEqual(tracker.state_map()["A1"], SeatState.OCCUPIED)
        self.assertEqual(tracker.state_map()["A2"], SeatState.UNKNOWN)


class LegacyStateMachineTests(unittest.TestCase):
    def test_upstream_signature_and_return_shape(self) -> None:
        machine = SeatStateMachine(["A1", "A2"], confirm_frames=3, release_frames=3)
        for _ in range(2):
            states = machine.update({"A1"}, {"A1": 0.9}, ts=100.0)
            self.assertFalse(states["A1"]["occupied"])
        states = machine.update({"A1"}, {"A1": 0.9}, ts=101.0)
        self.assertTrue(states["A1"]["occupied"])
        self.assertEqual(states["A1"]["confidence"], 0.9)
        self.assertEqual(set(states["A1"]), {"occupied", "confidence", "since"})
        for _ in range(3):
            states = machine.update(set(), {}, ts=102.0)
        self.assertFalse(states["A1"]["occupied"])
        self.assertEqual(states["A1"]["confidence"], 0.0)

    def test_legacy_empty_seat_ids_raises(self) -> None:
        with self.assertRaises(ValueError):
            SeatStateMachine([], 3, 3)


if __name__ == "__main__":
    unittest.main()
