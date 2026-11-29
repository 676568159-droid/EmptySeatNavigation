"""极简 IoU 跟踪器（够用版）。

需要更稳的多目标跟踪时，可把 update() 换成 ByteTrack / BoT-SORT，
保持返回 Track 列表的接口不变即可。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .detector import Detection


def iou(a: Detection, b: Detection) -> float:
    x1 = max(a.x1, b.x1)
    y1 = max(a.y1, b.y1)
    x2 = min(a.x2, b.x2)
    y2 = min(a.y2, b.y2)
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, a.x2 - a.x1) * max(0.0, a.y2 - a.y1)
    area_b = max(0.0, b.x2 - b.x1) * max(0.0, b.y2 - b.y1)
    return inter / (area_a + area_b - inter + 1e-9)


@dataclass
class Track:
    id: int
    det: Detection
    age: int = 0          # 连续匹配帧数
    missing: int = 0      # 连续丢失帧数


class IoUTracker:
    def __init__(self, iou_threshold: float = 0.25, max_missing: int = 10) -> None:
        self.iou_threshold = iou_threshold
        self.max_missing = max_missing
        self._next_id = 1
        self._tracks: list[Track] = []

    def update(self, detections: list[Detection]) -> list[Track]:
        # 贪心匹配：按 IoU 从高到低配对
        pairs: list[tuple[float, int, int]] = []
        for ti, track in enumerate(self._tracks):
            for di, det in enumerate(detections):
                score = iou(track.det, det)
                if score >= self.iou_threshold:
                    pairs.append((score, ti, di))
        pairs.sort(reverse=True)

        used_tracks: set[int] = set()
        used_dets: set[int] = set()
        for score, ti, di in pairs:
            if ti in used_tracks or di in used_dets:
                continue
            used_tracks.add(ti)
            used_dets.add(di)
            track = self._tracks[ti]
            track.det = detections[di]
            track.age += 1
            track.missing = 0

        for ti, track in enumerate(self._tracks):
            if ti not in used_tracks:
                track.missing += 1

        for di, det in enumerate(detections):
            if di not in used_dets:
                self._tracks.append(Track(id=self._next_id, det=det))
                self._next_id += 1

        self._tracks = [t for t in self._tracks if t.missing <= self.max_missing]
        return [t for t in self._tracks if t.missing == 0]
