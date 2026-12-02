"""基于 IoU 的多目标跟踪，优先延续最近出现的轨迹。"""

from __future__ import annotations

from dataclasses import dataclass, replace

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
    # IoU 是交集面积除以并集面积。两个框越重合，值越接近 1。
    return inter / (area_a + area_b - inter)


def _best_matches(scores: list[list[float]]) -> list[tuple[int, int]]:
    """用匈牙利算法给同一优先级的轨迹配对。零分表示不允许匹配。"""
    rows, cols = len(scores), len(scores[0])
    size = max(rows, cols)
    # 每个有效配对的奖励大于所有 IoU 改善之和，先保留更多 ID，再比较总 IoU。
    costs = [[0.0] * size for _ in range(size)]
    for row, values in enumerate(scores):
        for col, score in enumerate(values):
            if score > 0:
                costs[row][col] = -(size + 1 + score)

    # 下标 0 是增广路径的起点；其余行列从 1 开始编号。
    row_potential = [0.0] * (size + 1)
    col_potential = [0.0] * (size + 1)
    owner = [0] * (size + 1)
    for row in range(1, size + 1):
        owner[0] = row
        col = 0
        visited = [False] * (size + 1)
        slack = [float("inf")] * (size + 1)
        previous = [0] * (size + 1)
        while owner[col]:
            visited[col] = True
            current = owner[col]
            delta = float("inf")
            next_col = 0
            for candidate in range(1, size + 1):
                if visited[candidate]:
                    continue
                reduced = costs[current - 1][candidate - 1] - row_potential[current] - col_potential[candidate]
                if reduced < slack[candidate]:
                    slack[candidate] = reduced
                    previous[candidate] = col
                if slack[candidate] < delta:
                    delta, next_col = slack[candidate], candidate
            for candidate in range(size + 1):
                if visited[candidate]:
                    row_potential[owner[candidate]] += delta
                    col_potential[candidate] -= delta
                else:
                    slack[candidate] -= delta
            col = next_col
        while col:
            parent = previous[col]
            owner[col] = owner[parent]
            col = parent
    return [(owner[j] - 1, j - 1) for j in range(1, cols + 1)
            if owner[j] <= rows and scores[owner[j] - 1][j - 1] > 0]


@dataclass
class Track:
    id: int
    det: Detection
    age: int = 0          # 新建轨迹后的累计匹配帧数
    missing: int = 0      # 连续丢失帧数
    velocity: tuple[float, float] = (0.0, 0.0)  # 每帧中心点位移

    def predicted_box(self) -> Detection:
        """短暂漏检后，按最近的移动方向估计当前帧的位置。"""
        dx, dy = (speed * (self.missing + 1) for speed in self.velocity)
        return replace(
            self.det,
            x1=self.det.x1 + dx,
            y1=self.det.y1 + dy,
            x2=self.det.x2 + dx,
            y2=self.det.y2 + dy,
        )


class IoUTracker:
    def __init__(self, iou_threshold: float = 0.25, max_missing: int = 10) -> None:
        if not 0.0 < iou_threshold <= 1.0:
            raise ValueError("Tracking IoU threshold must be greater than 0 and at most 1")
        if max_missing < 0:
            raise ValueError("Maximum missing frames must be 0 or greater")
        self.iou_threshold = iou_threshold
        self.max_missing = max_missing
        self._next_id = 1
        self._tracks: list[Track] = []

    def update(self, detections: list[Detection]) -> list[Track]:
        groups: dict[int, list[int]] = {}
        for index, track in enumerate(self._tracks):
            groups.setdefault(track.missing, []).append(index)

        used_tracks: set[int] = set()
        used_dets: set[int] = set()
        for missing in sorted(groups):
            available = [i for i in range(len(detections)) if i not in used_dets]
            if not available:
                break
            indices = groups[missing]
            scores = []
            for index in indices:
                track = self._tracks[index]
                predicted = track.predicted_box() if track.missing else track.det
                overlaps = [iou(predicted, detections[i]) for i in available]
                if track.missing:
                    # 行人在遮挡期间可能停下，也保留原位置的候选。
                    overlaps = [
                        score if score >= self.iou_threshold else iou(track.det, detections[i])
                        for i, score in zip(available, overlaps)
                    ]
                scores.append([score if score >= self.iou_threshold else 0.0 for score in overlaps])
            for row, col in _best_matches(scores):
                ti, di = indices[row], available[col]
                used_tracks.add(ti)
                used_dets.add(di)
                track = self._tracks[ti]
                detection = detections[di]
                prev_x, prev_y = track.det.center
                x, y = detection.center
                elapsed = track.missing + 1
                track.velocity = ((x - prev_x) / elapsed, (y - prev_y) / elapsed)
                track.det = detection
                track.age += 1
                track.missing = 0

        for ti, track in enumerate(self._tracks):
            if ti not in used_tracks:
                track.missing += 1

        for di, det in enumerate(detections):
            if di not in used_dets:
                self._tracks.append(Track(id=self._next_id, det=det))
                self._next_id += 1

        # 短暂丢失的轨迹留待后续帧找回 ID。当前帧只输出有检测框的轨迹。
        self._tracks = [t for t in self._tracks if t.missing <= self.max_missing]
        return [t for t in self._tracks if t.missing == 0]
