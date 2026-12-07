"""座位映射：点在多边形内、最近邻兜底、多人同座。polygon 为必填字段。"""

from __future__ import annotations

from vision.seat_mapping import assign_seats, point_in_polygon, polygon_center

SQUARE = [[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0]]


def test_point_in_polygon_center_inside():
    assert point_in_polygon((5.0, 5.0), SQUARE) is True


def test_point_in_polygon_outside():
    assert point_in_polygon((-1.0, 5.0), SQUARE) is False
    assert point_in_polygon((5.0, 11.0), SQUARE) is False


def test_point_in_polygon_needs_three_points():
    assert point_in_polygon((0.0, 0.0), [[0.0, 0.0], [1.0, 1.0]]) is False
    try:
        point_in_polygon((0.0, 0.0), [])
    except ValueError:
        pass
    else:
        raise AssertionError("空多边形应抛 ValueError")


def test_polygon_center():
    assert polygon_center(SQUARE) == (5.0, 5.0)
    assert polygon_center([]) == (0.0, 0.0)


def _layout() -> dict:
    return {
        "cameraId": "cam",
        "seats": [
            {
                "id": "A1",
                "center": [50.0, 50.0],
                "polygon": [[0.0, 0.0], [100.0, 0.0], [100.0, 100.0], [0.0, 100.0]],
            },
            {
                "id": "A2",
                "center": [250.0, 50.0],
                "polygon": [
                    [200.0, 0.0],
                    [300.0, 0.0],
                    [300.0, 100.0],
                    [200.0, 100.0],
                ],
            },
        ],
    }


def test_assign_seats_inside_polygon():
    result = assign_seats(_layout(), [(1, (50.0, 50.0))])
    assert result == {"A1": [1]}


def test_assign_seats_nearest_fallback_within_threshold():
    # 150 在走道上，但离 A1 中心 100px，阈值 150 时应兜底到 A1
    result = assign_seats(_layout(), [(2, (150.0, 50.0))], max_distance=150.0)
    assert result == {"A1": [2]}


def test_assign_seats_beyond_threshold():
    result = assign_seats(_layout(), [(3, (500.0, 500.0))], max_distance=150.0)
    assert result == {}


def test_assign_seats_multiple_people_same_seat():
    result = assign_seats(_layout(), [(1, (50.0, 50.0)), (2, (60.0, 60.0))])
    assert result == {"A1": [1, 2]}


def test_assign_seats_skips_seat_without_polygon():
    # 新契约：polygon 必填（见 docs/api.md）；只有 center 的座位不参与分配。
    layout = {"cameraId": "cam", "seats": [{"id": "A1", "center": [50.0, 50.0]}]}
    result = assign_seats(layout, [(1, (55.0, 55.0))], max_distance=150.0)
    assert result == {}


def test_assign_seats_empty_layout():
    assert assign_seats({}, [(1, (0.0, 0.0))]) == {}
