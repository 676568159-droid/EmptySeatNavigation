"""Regression tests for ID assignment across nearby and briefly missing people."""
import unittest

from vision.detector import Detection
from vision.tracker import IoUTracker


def boxes(*left_edges):
    return [Detection(x, 0, x + 10, 20) for x in left_edges]


class TrackerTest(unittest.TestCase):
    def test_two_nearby_people_keep_both_ids(self):
        tracker = IoUTracker()
        tracker.update(boxes(10, 17))
        tracks = tracker.update(boxes(12, 6))
        self.assertEqual({t.id: t.det.x1 for t in tracks}, {1: 6, 2: 12})

    def test_recent_tracks_have_priority(self):
        tracker = IoUTracker()
        tracker.update(boxes(0, 12))
        tracker.update(boxes(8))
        self.assertEqual([t.id for t in tracker.update(boxes(3))], [2])
        tracker.update([])
        self.assertEqual([t.id for t in tracker.update(boxes(3))], [2])

    def test_moving_person_recovers_id_after_occlusion(self):
        tracker = IoUTracker()
        tracker.update(boxes(0, 45))
        tracker.update(boxes(3, 42))
        for right_person in (39, 36, 33, 30):
            self.assertEqual([t.id for t in tracker.update(boxes(right_person))], [2])
        tracks = tracker.update(boxes(18, 27))
        self.assertEqual({t.id: t.det.x1 for t in tracks}, {1: 18, 2: 27})
