"""视觉算法 B 的单元测试：标定、ROI、匹配、旧接口兼容。"""

from __future__ import annotations

import itertools
import json
import unittest
from pathlib import Path

import numpy as np

from tools.simulator import CALIB_PLAN_POINTS, TRUE_PLAN_TO_IMAGE, project_true
from vision.seat_mapping import (
    Calibration,
    Detection,
    Seat,
    SeatMap,
    SeatMatcher,
    SeatMatcherConfig,
    assign_seats,
    linear_sum_assignment,
    point_in_polygon,
    polygon_center,
)

ROOT = Path(__file__).resolve().parents[1]


class CalibrationTests(unittest.TestCase):
    def test_recovers_homography_and_inverse(self) -> None:
        image_points = project_true(CALIB_PLAN_POINTS)
        cal = Calibration.from_correspondences(
            image_points,
            CALIB_PLAN_POINTS,
            image_size=(1920, 1080),
            plan_size=(14.0, 9.0),
        )
        self.assertLess(cal.reprojection_rmse_m, 1e-8)
        self.assertEqual(cal.inlier_count, len(CALIB_PLAN_POINTS))
        # 正反投影闭合
        plan = np.array([[2.0, 0.7], [11.5, 7.4], [7.0, 4.5]])
        image = cal.plan_to_image_points(plan)
        back = cal.image_to_plan_points(image)
        np.testing.assert_allclose(back, plan, atol=1e-7)

    def test_ransac_rejects_single_outlier(self) -> None:
        image_points = project_true(CALIB_PLAN_POINTS)
        noisy = image_points.copy()
        noisy[3] += np.array([40.0, -30.0])
        cal = Calibration.from_correspondences(
            noisy,
            CALIB_PLAN_POINTS,
            ransac_threshold_m=0.12,
        )
        self.assertFalse(cal.inlier_mask[3])
        self.assertLess(cal.reprojection_rmse_m, 0.02)

    def test_four_points_is_enough(self) -> None:
        image_points = project_true(CALIB_PLAN_POINTS[:4])
        cal = Calibration.from_correspondences(image_points, CALIB_PLAN_POINTS[:4])
        self.assertLess(cal.reprojection_rmse_m, 1e-8)
        point = cal.image_to_plan_point(image_points[0])
        np.testing.assert_allclose(point, CALIB_PLAN_POINTS[0], atol=1e-8)

    def test_identity_calibration(self) -> None:
        cal = Calibration.identity(image_size=(1920, 1080), plan_size=(1920, 1080))
        point = cal.image_to_plan_point((100.0, 200.0))
        np.testing.assert_allclose(point, (100.0, 200.0))

    def test_degenerate_points_raise(self) -> None:
        # 4 个共线点
        image = np.array([[0, 0], [10, 0], [20, 0], [30, 0]], dtype=float)
        plan = np.array([[0, 0], [1, 0], [2, 0], [3, 0]], dtype=float)
        with self.assertRaises(ValueError):
            Calibration.from_correspondences(image, plan)


class GeometryTests(unittest.TestCase):
    def test_point_in_polygon_and_center(self) -> None:
        polygon = [[0, 0], [2, 0], [2, 1], [0, 1]]
        self.assertTrue(point_in_polygon((1, 0.5), polygon))
        self.assertFalse(point_in_polygon((3, 0.5), polygon))
        np.testing.assert_allclose(polygon_center(polygon), (1.0, 0.5))

    def test_seat_distance(self) -> None:
        seat = Seat("S1", np.array([[0, 0], [1, 0], [1, 1], [0, 1]], float))
        self.assertEqual(seat.distance_to((0.5, 0.5)), 0.0)
        self.assertAlmostEqual(seat.distance_to((2.0, 0.5)), 1.0)
        self.assertAlmostEqual(seat.distance_to((2.0, 0.5), margin_m=0.2), 0.8)

    def test_hungarian_matches_bruteforce(self) -> None:
        rng = np.random.default_rng(12)
        for n, m in itertools.product(range(1, 5), repeat=2):
            for _ in range(20):
                cost = rng.random((n, m))
                pairs = linear_sum_assignment(cost)
                got = sum(cost[i, j] for i, j in pairs)
                if n <= m:
                    best = min(
                        sum(cost[i, j] for i, j in zip(range(n), cols))
                        for cols in itertools.permutations(range(m), n)
                    )
                else:
                    best = min(
                        sum(cost[i, j] for i, j in zip(rows, range(m)))
                        for rows in itertools.permutations(range(n), m)
                    )
                self.assertAlmostEqual(got, best, places=9)


class MatcherTests(unittest.TestCase):
    def _scene(self) -> tuple[Calibration, SeatMap]:
        cal = Calibration.identity(image_size=(200, 100), plan_size=(200, 100))
        seats = [
            Seat("S1", np.array([[10, 10], [30, 10], [30, 30], [10, 30]], float)),
            Seat("S2", np.array([[40, 10], [60, 10], [60, 30], [40, 30]], float)),
        ]
        return cal, SeatMap(seats, plan_size=(200, 100))

    def test_matches_two_people_without_conflict(self) -> None:
        cal, seats = self._scene()
        matcher = SeatMatcher(
            cal, seats, SeatMatcherConfig(max_distance_m=15.0, roi_margin_m=0.0)
        )
        result = matcher.match(
            [
                Detection(foot_point=(20, 20), track_id="p1", confidence=0.9),
                Detection(foot_point=(50, 20), track_id="p2", confidence=0.9),
            ]
        )
        self.assertEqual(result.matched_seat_ids, {"S1", "S2"})
        self.assertEqual(len(result.unmatched_detections), 0)

    def test_gate_rejects_far_detection(self) -> None:
        cal, seats = self._scene()
        matcher = SeatMatcher(
            cal, seats, SeatMatcherConfig(max_distance_m=5.0, roi_margin_m=0.0)
        )
        result = matcher.match([Detection(foot_point=(100, 80), track_id="p1")])
        self.assertEqual(result.matches, [])
        self.assertEqual(len(result.unmatched_detections), 1)

    def test_sticky_prefers_previous_seat(self) -> None:
        cal, seats = self._scene()
        matcher = SeatMatcher(
            cal,
            seats,
            SeatMatcherConfig(max_distance_m=30.0, roi_margin_m=0.0, sticky_bonus=1.0),
        )
        first = matcher.match([Detection(foot_point=(20, 20), track_id="p1")], now=0.0)
        self.assertEqual(first.matches[0].seat_id, "S1")
        # 脚点位于两座位之间；sticky 应把它拉回 S1。
        second = matcher.match([Detection(foot_point=(35, 20), track_id="p1")], now=0.5)
        self.assertEqual(second.matches[0].seat_id, "S1")

    def test_track_deduplication(self) -> None:
        cal, seats = self._scene()
        matcher = SeatMatcher(
            cal, seats, SeatMatcherConfig(max_distance_m=30.0, roi_margin_m=0.0)
        )
        result = matcher.match(
            [
                Detection(foot_point=(20, 20), track_id="p1", confidence=0.5),
                Detection(foot_point=(50, 20), track_id="p1", confidence=0.9),
            ]
        )
        self.assertEqual(len(result.matches), 1)
        self.assertEqual(result.matches[0].seat_id, "S2")


class LegacyLayoutTests(unittest.TestCase):
    def test_assign_seats_inside_and_fallback(self) -> None:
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
        self.assertEqual(assign_seats(layout, [], 10.0), {})

    def test_from_layout_roundtrip(self) -> None:
        raw = json.loads((ROOT / "config" / "seats.json").read_text(encoding="utf-8-sig"))
        seat_map = SeatMap.from_layout(raw)
        self.assertEqual(len(seat_map), len(raw["seats"]))
        self.assertEqual(seat_map.plan_size, (1920.0, 1080.0))
        exported = seat_map.to_layout()
        self.assertEqual(len(exported["seats"]), len(raw["seats"]))
        self.assertIn("polygon", exported["seats"][0])
        # 旧布局也能直接走 from_dict / to_layout，并保留标注中心
        loaded = SeatMap.from_dict(raw)
        self.assertEqual(len(loaded), len(raw["seats"]))
        self.assertEqual(loaded.plan_size, (1920.0, 1080.0))
        self.assertEqual(loaded.to_layout()["seats"][0]["center"], raw["seats"][0]["center"])


if __name__ == "__main__":
    unittest.main()
