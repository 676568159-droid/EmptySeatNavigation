"""IoU 跟踪器：匹配、ID 稳定、丢失淘汰。"""

from __future__ import annotations

from vision.detector import Detection
from vision.tracker import IoUTracker, iou


def det(x1: float, y1: float, x2: float, y2: float, score: float = 0.9) -> Detection:
    return Detection(x1=x1, y1=y1, x2=x2, y2=y2, score=score)


def test_iou_identical_and_disjoint():
    a = det(0, 0, 10, 20)
    assert iou(a, a) == 1.0
    assert iou(a, det(20, 0, 30, 20)) == 0.0


def test_iou_partial_overlap():
    value = iou(det(0, 0, 10, 10), det(5, 0, 15, 10))
    assert 0.0 < value < 1.0


def test_tracker_keeps_id_when_iou_matches():
    tracker = IoUTracker(iou_threshold=0.25)
    first = tracker.update([det(0, 0, 10, 20)])
    assert [t.id for t in first] == [1]

    second = tracker.update([det(1, 0, 11, 20)])
    assert [t.id for t in second] == [1]
    assert second[0].age == 1


def test_tracker_creates_new_ids_for_new_people():
    tracker = IoUTracker()
    tracks = tracker.update([det(0, 0, 10, 20), det(100, 0, 110, 20)])
    assert sorted(t.id for t in tracks) == [1, 2]


def test_tracker_drops_track_after_max_missing():
    tracker = IoUTracker(iou_threshold=0.25, max_missing=1)
    assert [t.id for t in tracker.update([det(0, 0, 10, 20)])] == [1]
    assert tracker.update([]) == []
    assert tracker.update([]) == []

    # 旧轨迹已删除，新目标必须拿到新 ID
    assert [t.id for t in tracker.update([det(0, 0, 10, 20)])] == [2]


def test_tracker_returns_only_visible_tracks():
    tracker = IoUTracker(iou_threshold=0.25, max_missing=5)
    tracker.update([det(0, 0, 10, 20)])
    assert tracker.update([]) == []
