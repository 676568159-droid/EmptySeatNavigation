"""坐标 → 座位归属：多边形命中优先，最近邻兜底。"""

from __future__ import annotations


def point_in_polygon(point: tuple[float, float], polygon: list[list[float]]) -> bool:
    """射线法。polygon 为 [[x, y], ...]。"""
    x, y = point
    inside = False
    n = len(polygon)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i][0], polygon[i][1]
        xj, yj = polygon[j][0], polygon[j][1]
        if (yi > y) != (yj > y):
            x_cross = (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi
            if x < x_cross:
                inside = not inside
        j = i
    return inside


def polygon_center(polygon: list[list[float]]) -> tuple[float, float]:
    if not polygon:
        return (0.0, 0.0)
    xs = [p[0] for p in polygon]
    ys = [p[1] for p in polygon]
    return (sum(xs) / len(xs), sum(ys) / len(ys))


def assign_seats(
    layout: dict,
    points: list[tuple[int, tuple[float, float]]],
    max_distance: float = 150.0,
) -> dict[str, list[int]]:
    """把 (track_id, 落脚点) 分到座位上。

    返回 {seat_id: [track_id, ...]}，只包含有人的座位。
    """
    seats = layout.get("seats", [])
    result: dict[str, list[int]] = {}

    for track_id, pt in points:
        hit = None
        for seat in seats:
            poly = seat.get("polygon") or []
            if poly and point_in_polygon(pt, poly):
                hit = seat["id"]
                break
        if hit is None:
            # 兜底：离哪个座位中心最近（处理落脚点落在走道/边界的情况）
            best_id, best_d = None, max_distance
            for seat in seats:
                cx, cy = seat.get("center") or polygon_center(seat.get("polygon") or [])
                d = ((pt[0] - cx) ** 2 + (pt[1] - cy) ** 2) ** 0.5
                if d < best_d:
                    best_id, best_d = seat["id"], d
            hit = best_id
        if hit is not None:
            result.setdefault(hit, []).append(track_id)

    return result
