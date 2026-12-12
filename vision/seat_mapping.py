"""座位映射与占用证据（视觉算法 B 的核心模块）。

职责
----
1. 画面标定：用 >=4 组「图像像素点 <-> 平面米制坐标」对应点求单应矩阵，
   支持 RANSAC 剔除标注粗差，输出重投影误差供现场验收。
2. 座位 ROI：在平面坐标系中定义座位多边形，并反投影回画面用于可视化/掩码。
3. 人-座位匹配：把 Algorithm A 的人体框（默认取框底边中点作为脚点）投影到
   平面，按座位 ROI 距离做带门限的全局最优分配（Hungarian），并利用轨迹
   历史做 sticky 约束，减少相邻座位之间的身份跳变。

坐标系约定
----------
- image: 像素坐标，原点在左上角，x 向右，y 向下。
- plan : 米制坐标，原点在平面图左上角，x 向右，y 向下，单位米。
  单应矩阵负责两种坐标之间的透视变换。

依赖
----
仅强依赖 numpy；不依赖 OpenCV / SciPy。PIL 只在生成 ROI 掩码时按需导入。

典型用法
--------
>>> calib = Calibration.from_correspondences(image_points, plan_points)
>>> seat_map = SeatMap.from_tables(tables, plan_size=(14.0, 9.0))
>>> matcher = SeatMatcher(calib, seat_map)
>>> result = matcher.match(detections, now=time.monotonic())
>>> result.matches[0].seat_id
'T01-A1'
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

import numpy as np

LOGGER = logging.getLogger(__name__)

EPS = 1e-9
_BIG = 1e6

Point = tuple[float, float]
BBox = tuple[float, float, float, float]


# ---------------------------------------------------------------------------
# 基础几何工具
# ---------------------------------------------------------------------------


def _points_array(points: Any, *, name: str = "points") -> np.ndarray:
    """把输入转换为 (N, 2) 的 float64 数组，并校验有限值。"""
    arr = np.asarray(points, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[1] != 2:
        raise ValueError(f"{name} 必须是 (N, 2) 的坐标数组，实际 shape={arr.shape}")
    if arr.shape[0] == 0:
        raise ValueError(f"{name} 不能为空")
    if not np.isfinite(arr).all():
        raise ValueError(f"{name} 包含 NaN/Inf")
    return arr


def _as_point(point: Any, *, name: str = "point") -> np.ndarray:
    arr = np.asarray(point, dtype=np.float64).reshape(-1)
    if arr.shape != (2,) or not np.isfinite(arr).all():
        raise ValueError(f"{name} 必须是有限的 (x, y) 坐标")
    return arr


def _normalize_points(points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Hartley 归一化，提升 DLT 数值稳定性。"""
    centroid = points.mean(axis=0)
    shifted = points - centroid
    mean_dist = float(np.mean(np.linalg.norm(shifted, axis=1)))
    scale = math.sqrt(2.0) / mean_dist if mean_dist > EPS else 1.0
    norm = shifted * scale
    transform = np.array(
        [[scale, 0.0, -scale * centroid[0]], [0.0, scale, -scale * centroid[1]], [0.0, 0.0, 1.0]],
        dtype=np.float64,
    )
    return norm, transform


def _fit_homography(image_points: np.ndarray, plan_points: np.ndarray) -> np.ndarray:
    """DLT + 归一化，求 image -> plan 的单应矩阵。"""
    if len(image_points) < 4 or len(plan_points) < 4:
        raise ValueError("单应矩阵至少需要 4 组对应点")
    if len(image_points) != len(plan_points):
        raise ValueError("图像点与平面点数量不一致")

    img_n, t_img = _normalize_points(image_points)
    plan_n, t_plan = _normalize_points(plan_points)

    rows: list[list[float]] = []
    for (u, v), (x, y) in zip(img_n, plan_n):
        rows.append([-u, -v, -1.0, 0.0, 0.0, 0.0, x * u, x * v, x])
        rows.append([0.0, 0.0, 0.0, -u, -v, -1.0, y * u, y * v, y])
    a = np.asarray(rows, dtype=np.float64)

    try:
        _, singular_values, vt = np.linalg.svd(a, full_matrices=True)
    except np.linalg.LinAlgError as exc:  # pragma: no cover - 极小概率
        raise ValueError("SVD 求解单应矩阵失败") from exc

    if len(singular_values) < 2 or singular_values[-2] <= 1e-10:
        raise ValueError("对应点退化（共线或重合），无法求解单应矩阵")

    h_norm = vt[-1].reshape(3, 3)
    h = np.linalg.inv(t_plan) @ h_norm @ t_img
    if abs(h[2, 2]) > EPS:
        h = h / h[2, 2]
    else:  # pragma: no cover - 正常场景几乎不会发生
        h = h / np.linalg.norm(h)

    if not np.isfinite(h).all():
        raise ValueError("单应矩阵包含 NaN/Inf")
    return h


def _apply_homography(matrix: np.ndarray, points: Any) -> np.ndarray:
    """对 (N, 2) 点应用 3x3 单应矩阵，返回 (N, 2)。"""
    pts = np.asarray(points, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[1] != 2:
        raise ValueError("points 必须是 (N, 2)")
    if not np.isfinite(pts).all():
        raise ValueError("points 包含 NaN/Inf")

    homogeneous = np.concatenate([pts, np.ones((len(pts), 1), dtype=np.float64)], axis=1)
    mapped = homogeneous @ matrix.T
    w = mapped[:, 2]
    out = np.full((len(pts), 2), np.nan, dtype=np.float64)
    valid = np.abs(w) > 1e-12
    out[valid] = mapped[valid, :2] / w[valid, None]
    return out


def _polygon_area(polygon: np.ndarray) -> float:
    x = polygon[:, 0]
    y = polygon[:, 1]
    return 0.5 * abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))


def _polygon_centroid(polygon: np.ndarray) -> np.ndarray:
    """多边形面积质心；退化时回退到顶点均值。"""
    x = polygon[:, 0]
    y = polygon[:, 1]
    cross = x * np.roll(y, -1) - np.roll(x, -1) * y
    signed_area = 0.5 * float(np.sum(cross))
    if abs(signed_area) < 1e-12:
        return polygon.mean(axis=0)
    cx = float(np.sum((x + np.roll(x, -1)) * cross)) / (6.0 * signed_area)
    cy = float(np.sum((y + np.roll(y, -1)) * cross)) / (6.0 * signed_area)
    return np.array([cx, cy], dtype=np.float64)


def polygon_center(polygon: Any) -> tuple[float, float]:
    """兼容旧接口：返回多边形中心；空多边形返回 (0.0, 0.0)。"""
    try:
        poly = np.asarray(polygon, dtype=np.float64)
    except (TypeError, ValueError):
        return (0.0, 0.0)
    if poly.ndim != 2 or poly.shape[1] != 2 or len(poly) == 0:
        return (0.0, 0.0)
    center = _polygon_centroid(poly)
    return (float(center[0]), float(center[1]))


def _segment_distance(point: np.ndarray, a: np.ndarray, b: np.ndarray) -> float:
    ab = b - a
    denom = float(np.dot(ab, ab))
    if denom <= EPS:
        return float(np.linalg.norm(point - a))
    t = float(np.dot(point - a, ab)) / denom
    t = max(0.0, min(1.0, t))
    projection = a + t * ab
    return float(np.linalg.norm(point - projection))


def point_in_polygon(point: Any, polygon: Any, *, boundary_tol: float = 1e-9) -> bool:
    """射线法判断点是否在多边形内（包含边界，边界由距离容差判定）。

    兼容旧接口：无效/少于 3 个顶点的多边形返回 ``False``，不抛异常。
    需要严格校验配置时，使用 :class:`Seat` / :class:`SeatMap` 构造器。
    """
    p = _as_point(point)
    try:
        poly = _points_array(polygon, name="polygon")
    except (TypeError, ValueError):
        return False
    if len(poly) < 3:
        return False

    x, y = float(p[0]), float(p[1])
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = float(poly[i, 0]), float(poly[i, 1])
        xj, yj = float(poly[j, 0]), float(poly[j, 1])
        intersects = (yi > y) != (yj > y)
        if intersects:
            x_cross = (xj - xi) * (y - yi) / (yj - yi) + xi
            if x < x_cross:
                inside = not inside
        j = i

    if inside:
        return True
    if boundary_tol > 0:
        for i in range(len(poly)):
            a = poly[i]
            b = poly[(i + 1) % len(poly)]
            if _segment_distance(p, a, b) <= boundary_tol:
                return True
    return False


def point_polygon_distance(point: Any, polygon: Any) -> float:
    """点到多边形的最短距离；点在多边形内（含边界）时返回 0。"""
    p = _as_point(point)
    poly = _points_array(polygon, name="polygon")
    if len(poly) < 3:
        raise ValueError("多边形至少需要 3 个顶点")
    if point_in_polygon(p, poly):
        return 0.0
    return min(
        _segment_distance(p, poly[i], poly[(i + 1) % len(poly)]) for i in range(len(poly))
    )


def _rotate_points(points: np.ndarray, angle_deg: float) -> np.ndarray:
    theta = math.radians(angle_deg)
    c, s = math.cos(theta), math.sin(theta)
    rotation = np.array([[c, -s], [s, c]], dtype=np.float64)
    return points @ rotation.T


def _bbox_tuple(values: Any) -> BBox:
    bbox = tuple(float(v) for v in values)
    if len(bbox) != 4 or not all(math.isfinite(v) for v in bbox):
        raise ValueError("bbox 必须是有限的 (x1, y1, x2, y2)")
    x1, y1, x2, y2 = bbox
    if x2 < x1 or y2 < y1:
        raise ValueError(f"bbox 顺序错误: {bbox}")
    return bbox  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# 相机标定
# ---------------------------------------------------------------------------


@dataclass
class Calibration:
    """图像像素坐标与平面米制坐标之间的单应变换。

    Attributes
    ----------
    image_to_plan:
        3x3 单应矩阵，把齐次图像坐标映射到平面坐标。
    image_size / plan_size:
        可选尺寸，仅用于输出与校验，不参与投影。
    reprojection_rmse_m:
        标定点在平面上的重投影 RMSE（米），越小越好；现场建议 < 0.08 m。
    """

    image_to_plan: np.ndarray
    image_size: tuple[int, int] | None = None
    plan_size: tuple[float, float] | None = None
    reprojection_rmse_m: float = 0.0
    reprojection_max_m: float = 0.0
    point_count: int = 0
    inlier_count: int = 0
    inlier_mask: list[bool] = field(default_factory=list)
    correspondences: list[tuple[Point, Point]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    image_to_plan_inv: np.ndarray = field(init=False, repr=False)

    def __post_init__(self) -> None:
        h = np.asarray(self.image_to_plan, dtype=np.float64)
        if h.shape != (3, 3) or not np.isfinite(h).all():
            raise ValueError("image_to_plan 必须是有限的 3x3 矩阵")
        if abs(h[2, 2]) > EPS:
            h = h / h[2, 2]
        try:
            h_inv = np.linalg.inv(h)
        except np.linalg.LinAlgError as exc:
            raise ValueError("单应矩阵不可逆") from exc
        if not np.isfinite(h_inv).all():
            raise ValueError("单应矩阵逆矩阵包含 NaN/Inf")
        self.image_to_plan = h
        self.image_to_plan_inv = h_inv
        if self.image_size is not None:
            w, hgt = self.image_size
            if w <= 0 or hgt <= 0:
                raise ValueError("image_size 必须为正")
        if self.plan_size is not None:
            w, hgt = self.plan_size
            if w <= 0 or hgt <= 0:
                raise ValueError("plan_size 必须为正")

    # -- 构造 ---------------------------------------------------------
    @classmethod
    def from_correspondences(
        cls,
        image_points: Any,
        plan_points: Any,
        *,
        image_size: tuple[int, int] | None = None,
        plan_size: tuple[float, float] | None = None,
        ransac_threshold_m: float = 0.10,
        ransac_max_iters: int = 1500,
        ransac_seed: int = 2024,
        min_inliers: int = 4,
        metadata: Mapping[str, Any] | None = None,
    ) -> "Calibration":
        """由 >=4 组对应点求单应矩阵，默认使用 RANSAC 抗标注粗差。

        参数
        ----
        image_points, plan_points:
            形状 (N, 2)，一一对应。
        ransac_threshold_m:
            平面坐标下的内点阈值（米）。现场标定建议 0.08~0.15。
        min_inliers:
            RANSAC 最少内点数，不得小于 4。
        """
        img = _points_array(image_points, name="image_points")
        plan = _points_array(plan_points, name="plan_points")
        if len(img) != len(plan):
            raise ValueError("image_points 与 plan_points 数量必须一致")
        if len(img) < 4:
            raise ValueError("至少需要 4 组对应点")
        if ransac_threshold_m <= 0:
            raise ValueError("ransac_threshold_m 必须大于 0")
        if min_inliers < 4:
            raise ValueError("min_inliers 至少为 4")

        n = len(img)
        inlier_mask = np.ones(n, dtype=bool)

        if n > 4:
            best: tuple[int, float, np.ndarray, np.ndarray] | None = None
            rng = np.random.default_rng(ransac_seed)
            iterations = max(1, int(ransac_max_iters))
            for _ in range(iterations):
                sample = rng.choice(n, size=4, replace=False)
                try:
                    candidate = _fit_homography(img[sample], plan[sample])
                except (ValueError, np.linalg.LinAlgError):
                    continue
                projected = _apply_homography(candidate, img)
                if not np.isfinite(projected).all():
                    continue
                errors = np.linalg.norm(projected - plan, axis=1)
                mask = errors <= ransac_threshold_m
                count = int(mask.sum())
                if count < min_inliers:
                    continue
                # 内点更多优先；相同数量时 RMSE 更小优先。
                rmse = float(np.sqrt(np.mean(errors[mask] ** 2)))
                if best is None or count > best[0] or (
                    count == best[0] and rmse < best[1]
                ):
                    best = (count, rmse, mask, candidate)

            if best is None:
                LOGGER.warning("RANSAC 未找到足够内点，回退到全部对应点拟合")
            else:
                inlier_mask = best[2]
                if int(inlier_mask.sum()) >= 4 and int(inlier_mask.sum()) < n:
                    # 在内点上重新拟合，进一步降低偏差。
                    try:
                        _fit_homography(img[inlier_mask], plan[inlier_mask])
                    except ValueError:
                        pass
                elif int(inlier_mask.sum()) == n:
                    inlier_mask = np.ones(n, dtype=bool)

        try:
            h = _fit_homography(img[inlier_mask], plan[inlier_mask])
        except ValueError:
            if inlier_mask.all():
                raise
            LOGGER.warning("内点拟合失败，回退到全部对应点")
            inlier_mask = np.ones(n, dtype=bool)
            h = _fit_homography(img, plan)

        projected = _apply_homography(h, img)
        if not np.isfinite(projected).all():
            raise ValueError("标定点投影出现无穷远点，请检查对应点")
        errors = np.linalg.norm(projected - plan, axis=1)
        inlier_errors = errors[inlier_mask]
        if len(inlier_errors) == 0:
            inlier_errors = errors
            inlier_mask = np.ones(n, dtype=bool)

        correspondences = [
            ((float(i[0]), float(i[1])), (float(p[0]), float(p[1])))
            for i, p in zip(img, plan)
        ]
        return cls(
            image_to_plan=h,
            image_size=image_size,
            plan_size=plan_size,
            reprojection_rmse_m=float(np.sqrt(np.mean(inlier_errors**2))),
            reprojection_max_m=float(np.max(inlier_errors)),
            point_count=n,
            inlier_count=int(inlier_mask.sum()),
            inlier_mask=[bool(v) for v in inlier_mask],
            correspondences=correspondences,
            metadata=dict(metadata or {}),
        )

    @classmethod
    def from_config(cls, camera_config: Mapping[str, Any]) -> "Calibration":
        """从配置字典构造。支持 ``correspondences`` 为 [image, plan] 列表。"""
        pairs = camera_config.get("correspondences")
        if not pairs:
            raise ValueError("camera.correspondences 不能为空")
        image_points = []
        plan_points = []
        for idx, pair in enumerate(pairs):
            if isinstance(pair, Mapping):
                image_points.append(pair["image"])
                plan_points.append(pair["plan"])
            elif len(pair) == 2:
                image_points.append(pair[0])
                plan_points.append(pair[1])
            else:
                raise ValueError(f"correspondences[{idx}] 格式错误")
        image_size = camera_config.get("image_size")
        plan_size = camera_config.get("plan_size")
        return cls.from_correspondences(
            image_points,
            plan_points,
            image_size=tuple(image_size) if image_size else None,
            plan_size=tuple(plan_size) if plan_size else None,
            ransac_threshold_m=float(camera_config.get("ransac_threshold_m", 0.10)),
            ransac_max_iters=int(camera_config.get("ransac_max_iters", 1500)),
            ransac_seed=int(camera_config.get("ransac_seed", 2024)),
            metadata={"camera_id": camera_config.get("id")},
        )

    @classmethod
    def identity(
        cls,
        *,
        image_size: tuple[int, int] | None = None,
        plan_size: tuple[float, float] | None = None,
    ) -> "Calibration":
        """恒等变换：用于「图像像素坐标即工作坐标」的旧布局。

        此时座位多边形与脚点都用原图像素，``SeatMatcherConfig.max_distance_m``
        的数值单位也随之变为像素，请在配置中按像素设置。
        """
        return cls(
            image_to_plan=np.eye(3, dtype=np.float64),
            image_size=image_size,
            plan_size=plan_size,
            reprojection_rmse_m=0.0,
            reprojection_max_m=0.0,
            point_count=0,
            inlier_count=0,
            metadata={"mode": "identity"},
        )

    # -- 投影 ---------------------------------------------------------
    def image_to_plan_points(self, points: Any) -> np.ndarray:
        return _apply_homography(self.image_to_plan, points)

    def plan_to_image_points(self, points: Any) -> np.ndarray:
        return _apply_homography(self.image_to_plan_inv, points)

    def image_to_plan_point(self, point: Any) -> np.ndarray:
        return self.image_to_plan_points(_as_point(point).reshape(1, 2))[0]

    def plan_to_image_point(self, point: Any) -> np.ndarray:
        return self.plan_to_image_points(_as_point(point).reshape(1, 2))[0]

    def meters_per_pixel(self, image_point: Any) -> float:
        """图像点附近的局部地面分辨率（米/像素），用于评估远近视差。"""
        p = _as_point(image_point)
        offsets = np.array([[1.0, 0.0], [-1.0, 0.0], [0.0, 1.0], [0.0, -1.0]])
        projected = self.image_to_plan_points(p + offsets)
        if not np.isfinite(projected).all():
            return float("nan")
        distances = np.linalg.norm(projected - self.image_to_plan_point(p), axis=1)
        return float(np.mean(distances))

    def contains_image_point(self, point: Any, *, margin: float = 0.0) -> bool:
        if self.image_size is None:
            return True
        p = _as_point(point)
        w, h = self.image_size
        return (
            -margin <= p[0] <= w + margin
            and -margin <= p[1] <= h + margin
        )

    # -- 序列化 -------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "image_to_plan": self.image_to_plan.tolist(),
            "image_size": list(self.image_size) if self.image_size else None,
            "plan_size": list(self.plan_size) if self.plan_size else None,
            "reprojection_rmse_m": self.reprojection_rmse_m,
            "reprojection_max_m": self.reprojection_max_m,
            "point_count": self.point_count,
            "inlier_count": self.inlier_count,
            "inlier_mask": list(self.inlier_mask),
            "correspondences": [
                {"image": list(i), "plan": list(p)} for i, p in self.correspondences
            ],
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Calibration":
        pairs = data.get("correspondences") or []
        correspondences = [
            (tuple(item["image"]), tuple(item["plan"])) for item in pairs
        ]
        return cls(
            image_to_plan=np.asarray(data["image_to_plan"], dtype=np.float64),
            image_size=tuple(data["image_size"]) if data.get("image_size") else None,
            plan_size=tuple(data["plan_size"]) if data.get("plan_size") else None,
            reprojection_rmse_m=float(data.get("reprojection_rmse_m", 0.0)),
            reprojection_max_m=float(data.get("reprojection_max_m", 0.0)),
            point_count=int(data.get("point_count", len(correspondences))),
            inlier_count=int(data.get("inlier_count", len(correspondences))),
            inlier_mask=[bool(v) for v in data.get("inlier_mask", [])],
            correspondences=correspondences,  # type: ignore[arg-type]
            metadata=dict(data.get("metadata") or {}),
        )

    def save_json(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load_json(cls, path: str | Path) -> "Calibration":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


# ---------------------------------------------------------------------------
# 座位 ROI
# ---------------------------------------------------------------------------


@dataclass
class Seat:
    """一个座位在平面坐标系中的 ROI。

    多边形应覆盖「坐下的人」的脚部/椅面投影区域，而不是整张桌子。
    匹配时使用点到多边形的距离，因此多边形无需严格贴合椅子轮廓。
    """

    seat_id: str
    polygon: np.ndarray
    table_id: str | None = None
    side: str | None = None
    index: int | None = None
    label: str | None = None
    enabled: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        poly = np.asarray(self.polygon, dtype=np.float64)
        if poly.ndim != 2 or poly.shape[1] != 2 or len(poly) < 3:
            raise ValueError(f"座位 {self.seat_id} 的 polygon 必须是 (N>=3, 2)")
        if not np.isfinite(poly).all():
            raise ValueError(f"座位 {self.seat_id} 的 polygon 含 NaN/Inf")
        if _polygon_area(poly) <= 1e-6:
            raise ValueError(f"座位 {self.seat_id} 的 polygon 面积过小或退化")
        if not self.seat_id:
            raise ValueError("seat_id 不能为空")
        self.polygon = poly

    @property
    def center(self) -> np.ndarray:
        return _polygon_centroid(self.polygon)

    @property
    def area_m2(self) -> float:
        return _polygon_area(self.polygon)

    def contains(self, point: Any) -> bool:
        return point_in_polygon(point, self.polygon)

    def distance_to(self, point: Any, *, margin_m: float = 0.0) -> float:
        """点到座位 ROI 的距离；margin_m 会把 ROI 向外扩张。"""
        distance = point_polygon_distance(point, self.polygon)
        return max(0.0, distance - max(0.0, margin_m))

    def image_polygon(self, calibration: Calibration) -> np.ndarray:
        return calibration.plan_to_image_points(self.polygon)

    def to_dict(self) -> dict[str, Any]:
        return {
            "seat_id": self.seat_id,
            "polygon": self.polygon.tolist(),
            "table_id": self.table_id,
            "side": self.side,
            "index": self.index,
            "label": self.label,
            "enabled": self.enabled,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Seat":
        polygon = data.get("polygon")
        seat_id = data.get("seat_id", data.get("id"))
        if polygon is None:
            raise ValueError(f"座位 {seat_id} 缺少 polygon")
        if seat_id is None:
            raise ValueError("座位缺少 seat_id/id")
        metadata = dict(data.get("metadata") or {})
        if data.get("zone") and "zone" not in metadata:
            metadata["zone"] = data["zone"]
        if data.get("center") and "layout_center" not in metadata:
            metadata["layout_center"] = list(data["center"])
        return cls(
            seat_id=str(seat_id),
            polygon=np.asarray(polygon, dtype=np.float64),
            table_id=data.get("table_id"),
            side=data.get("side"),
            index=data.get("index"),
            label=data.get("label"),
            enabled=bool(data.get("enabled", True)),
            metadata=metadata,
        )


class SeatMap:
    """座位 ROI 集合，支持由桌子和座位参数生成。"""

    def __init__(
        self,
        seats: Iterable[Seat],
        *,
        plan_size: tuple[float, float] | None = None,
        name: str = "canteen",
        strict_bounds: bool = True,
    ) -> None:
        self.seats: list[Seat] = list(seats)
        self.plan_size = tuple(plan_size) if plan_size else None
        self.name = name
        self._by_id: dict[str, Seat] = {}
        for seat in self.seats:
            if seat.seat_id in self._by_id:
                raise ValueError(f"重复的 seat_id: {seat.seat_id}")
            self._by_id[seat.seat_id] = seat
        if not self.seats:
            raise ValueError("SeatMap 不能为空")
        if strict_bounds and self.plan_size is not None:
            self._validate_bounds()

    # -- 基础访问 -----------------------------------------------------
    @property
    def ids(self) -> list[str]:
        return [seat.seat_id for seat in self.seats]

    @property
    def enabled_ids(self) -> list[str]:
        return [seat.seat_id for seat in self.seats if seat.enabled]

    def __len__(self) -> int:
        return len(self.seats)

    def __iter__(self) -> Iterator[Seat]:
        return iter(self.seats)

    def get(self, seat_id: str) -> Seat:
        return self._by_id[seat_id]

    def __contains__(self, seat_id: object) -> bool:
        return seat_id in self._by_id

    def _validate_bounds(self) -> None:
        assert self.plan_size is not None
        width, height = self.plan_size
        for seat in self.seats:
            if (
                seat.polygon[:, 0].min() < -1e-6
                or seat.polygon[:, 1].min() < -1e-6
                or seat.polygon[:, 0].max() > width + 1e-6
                or seat.polygon[:, 1].max() > height + 1e-6
            ):
                raise ValueError(
                    f"座位 {seat.seat_id} 超出平面范围 ({width} x {height} m)"
                )

    def neighbors(self, seat_id: str, *, radius_m: float = 1.2) -> list[str]:
        center = self.get(seat_id).center
        result = []
        for other in self.seats:
            if other.seat_id == seat_id:
                continue
            if float(np.linalg.norm(other.center - center)) <= radius_m:
                result.append(other.seat_id)
        return result

    # -- 生成 ---------------------------------------------------------
    @classmethod
    def from_tables(
        cls,
        tables: Iterable[Mapping[str, Any]],
        *,
        plan_size: tuple[float, float] | None = None,
        seat_defaults: Mapping[str, Any] | None = None,
        name: str = "canteen",
    ) -> "SeatMap":
        """按餐桌布局生成座位。

        table 字段：id, center[x,y], length, width, rotation_deg,
        seats_per_side。座位沿桌子两条长边均匀排布，ID 形如
        ``T01-A1`` / ``T01-B1``。
        """
        defaults = dict(seat_defaults or {})
        seat_width = float(defaults.get("width", 0.50))
        seat_depth = float(defaults.get("depth", 0.45))
        gap = float(defaults.get("gap", 0.06))
        if seat_width <= 0 or seat_depth <= 0 or gap < 0:
            raise ValueError("座位 width/depth 必须为正，gap 不能为负")

        seats: list[Seat] = []
        for table in tables:
            table_id = str(table["id"])
            center = _as_point(table["center"], name=f"table {table_id} center")
            length = float(table["length"])
            width = float(table["width"])
            if length <= 0 or width <= 0:
                raise ValueError(f"桌子 {table_id} 的 length/width 必须为正")
            rotation = float(table.get("rotation_deg", 0.0))
            per_side = int(table.get("seats_per_side", 2))
            if per_side <= 0:
                continue

            pitch = length / per_side
            actual_width = float(
                table.get(
                    "seat_width",
                    min(seat_width, max(0.30, pitch - 0.08)),
                )
            )
            if actual_width <= 0 or actual_width > pitch + 1e-9:
                raise ValueError(f"桌子 {table_id} 的 seat_width 不合理: {actual_width}")

            for side_name, sign in (("A", -1.0), ("B", 1.0)):
                for i in range(per_side):
                    local_x = -length / 2.0 + (i + 0.5) * pitch
                    local_y = sign * (width / 2.0 + gap + seat_depth / 2.0)
                    local_center = np.array([local_x, local_y], dtype=np.float64)
                    half_w = actual_width / 2.0
                    half_d = seat_depth / 2.0
                    local_poly = np.array(
                        [
                            [-half_w, -half_d],
                            [half_w, -half_d],
                            [half_w, half_d],
                            [-half_w, half_d],
                        ],
                        dtype=np.float64,
                    )
                    world_poly = _rotate_points(local_poly + local_center, rotation) + center
                    seat_id = f"{table_id}-{side_name}{i + 1}"
                    seats.append(
                        Seat(
                            seat_id=seat_id,
                            polygon=world_poly,
                            table_id=table_id,
                            side=side_name,
                            index=i + 1,
                            label=seat_id,
                            metadata={
                                "table_center": center.tolist(),
                                "seat_width_m": actual_width,
                                "seat_depth_m": seat_depth,
                            },
                        )
                    )
        return cls(seats, plan_size=plan_size, name=name)

    @classmethod
    def from_layout(
        cls,
        layout: Mapping[str, Any],
        *,
        name: str | None = None,
        strict_bounds: bool = True,
    ) -> "SeatMap":
        """从仓库现有 ``config/seats.json``（图像像素多边形）构造座位图。

        这是与旧布局格式的桥接：``polygon`` / ``center`` 的单位是原图像素，
        不做任何缩放；若需要米制匹配，请使用标定后的 ``configs/*.json``。
        """
        image = layout.get("image") or {}
        width = image.get("width")
        height = image.get("height")
        plan_size = (float(width), float(height)) if width and height else None
        seats: list[Seat] = []
        for item in layout.get("seats") or []:
            polygon = item.get("polygon")
            if not polygon:
                continue
            seat = Seat(
                seat_id=str(item["id"]),
                polygon=np.asarray(polygon, dtype=np.float64),
                label=item.get("label"),
                metadata={"zone": item.get("zone")},
            )
            if item.get("center"):
                # 保留上游给的标注中心（可能不是面积质心），用于渲染。
                seat.metadata["layout_center"] = list(item["center"])
            seats.append(seat)
        if not seats:
            raise ValueError("layout 中没有任何有效座位")
        return cls(
            seats,
            plan_size=plan_size,
            name=name or str(layout.get("cameraId", "canteen")),
            strict_bounds=strict_bounds,
        )

    def to_layout(self, *, camera_id: str | None = None) -> dict[str, Any]:
        """导出为仓库现有 ``config/seats.json`` 格式（坐标按当前工作坐标）。"""
        width, height = self.plan_size if self.plan_size else (0.0, 0.0)
        seats = []
        for seat in self.seats:
            center = seat.metadata.get("layout_center") or seat.center
            zone = seat.metadata.get("zone") or seat.table_id or ""
            seats.append(
                {
                    "id": seat.seat_id,
                    "label": seat.label or seat.seat_id,
                    "zone": str(zone),
                    "polygon": [
                        [round(float(x), 2), round(float(y), 2)]
                        for x, y in seat.polygon
                    ],
                    "center": [
                        round(float(center[0]), 2),
                        round(float(center[1]), 2),
                    ],
                }
            )
        return {
            "cameraId": camera_id or self.name,
            "image": {"width": int(width), "height": int(height)},
            "seats": seats,
        }

    # -- 序列化 -------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "plan_size": list(self.plan_size) if self.plan_size else None,
            "seats": [seat.to_dict() for seat in self.seats],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, strict_bounds: bool = True) -> "SeatMap":
        plan_size_raw = data.get("plan_size")
        if plan_size_raw is None and data.get("image"):
            image = data["image"]
            if image.get("width") and image.get("height"):
                plan_size_raw = [image["width"], image["height"]]
        plan_size = tuple(plan_size_raw) if plan_size_raw else None
        if "seats" in data:
            seats = [Seat.from_dict(item) for item in data["seats"]]
            return cls(
                seats,
                plan_size=plan_size,
                name=str(data.get("name", "canteen")),
                strict_bounds=strict_bounds,
            )
        if "tables" in data:
            return cls.from_tables(
                data["tables"],
                plan_size=plan_size,
                seat_defaults=data.get("seat_defaults"),
                name=str(data.get("name", "canteen")),
            )
        raise ValueError("seat_map 必须包含 seats 或 tables")

    def save_json(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load_json(cls, path: str | Path) -> "SeatMap":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

    def roi_mask(
        self,
        calibration: Calibration,
        image_shape: tuple[int, int],
        *,
        seat_ids: Iterable[str] | None = None,
    ) -> np.ndarray:
        """生成 uint8 ROI 掩码（255=该座位）。需要 Pillow。

        image_shape 为 (height, width)，与 numpy/cv2 习惯一致。
        """
        try:
            from PIL import Image, ImageDraw
        except ImportError as exc:  # pragma: no cover - 仅可选功能
            raise RuntimeError("生成 ROI 掩码需要安装 Pillow: pip install pillow") from exc

        height, width = image_shape
        mask = Image.new("L", (int(width), int(height)), 0)
        draw = ImageDraw.Draw(mask)
        wanted = set(seat_ids) if seat_ids is not None else None
        for seat in self.seats:
            if wanted is not None and seat.seat_id not in wanted:
                continue
            if not seat.enabled:
                continue
            image_poly = seat.image_polygon(calibration)
            if not np.isfinite(image_poly).all():
                continue
            draw.polygon([tuple(map(float, p)) for p in image_poly], fill=255)
        return np.asarray(mask, dtype=np.uint8)


# ---------------------------------------------------------------------------
# 人体检测与匹配
# ---------------------------------------------------------------------------


@dataclass
class Detection:
    """Algorithm A 输出的一帧人体检测。

    默认脚点 = bbox 底边中点；若上游能给出更准确的地面接触点，优先使用
    ``foot_point``。track_id 用于 sticky 匹配，可缺省。
    """

    bbox: BBox | None = None
    track_id: str | None = None
    confidence: float = 1.0
    foot_point: Point | None = None
    class_name: str = "person"
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.bbox is not None:
            self.bbox = _bbox_tuple(self.bbox)
        if self.foot_point is not None:
            self.foot_point = tuple(float(v) for v in _as_point(self.foot_point))  # type: ignore[assignment]
        if self.track_id is not None:
            self.track_id = str(self.track_id)
        conf = float(self.confidence)
        if not math.isfinite(conf):
            raise ValueError("confidence 必须是有限数")
        self.confidence = max(0.0, min(1.0, conf))
        if self.bbox is None and self.foot_point is None:
            raise ValueError("Detection 至少需要 bbox 或 foot_point 之一")

    @property
    def anchor_point(self) -> np.ndarray:
        if self.foot_point is not None:
            return np.asarray(self.foot_point, dtype=np.float64)
        assert self.bbox is not None
        x1, _, x2, y2 = self.bbox
        return np.array([(x1 + x2) / 2.0, y2], dtype=np.float64)

    def to_dict(self) -> dict[str, Any]:
        return {
            "bbox": list(self.bbox) if self.bbox else None,
            "track_id": self.track_id,
            "confidence": self.confidence,
            "foot_point": list(self.foot_point) if self.foot_point else None,
            "class_name": self.class_name,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Detection":
        bbox = data.get("bbox", data.get("box"))
        track_id = data.get("track_id", data.get("trackId", data.get("id")))
        return cls(
            bbox=tuple(bbox) if bbox is not None else None,  # type: ignore[arg-type]
            track_id=str(track_id) if track_id is not None else None,
            confidence=float(data.get("confidence", data.get("score", 1.0))),
            foot_point=tuple(data["foot_point"]) if data.get("foot_point") else None,  # type: ignore[arg-type]
            class_name=str(data.get("class_name", "person")),
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass(frozen=True)
class SeatMatcherConfig:
    """匹配器参数。

    max_distance_m:
        脚点到座位 ROI 的最大允许距离（米）。超过即不匹配。
    roi_margin_m:
        将 ROI 外扩，容忍脚点标注/标定误差。
    confidence_penalty:
        低置信度检测的代价惩罚（归一化量纲），避免低质量框抢座。
    sticky_bonus:
        轨迹上一帧座位是同一座位时的代价折扣（归一化量纲）。
    """

    max_distance_m: float = 0.55
    roi_margin_m: float = 0.10
    confidence_penalty: float = 0.10
    sticky_bonus: float = 0.12
    sticky_ttl_s: float = 3.0
    min_detection_confidence: float = 0.25
    deduplicate_tracks: bool = True

    def __post_init__(self) -> None:
        if self.max_distance_m <= 0:
            raise ValueError("max_distance_m 必须大于 0")
        if self.roi_margin_m < 0:
            raise ValueError("roi_margin_m 不能为负")
        if not 0 <= self.confidence_penalty <= 1:
            raise ValueError("confidence_penalty 应在 [0, 1]")
        if not 0 <= self.sticky_bonus <= 1:
            raise ValueError("sticky_bonus 应在 [0, 1]")
        if self.sticky_ttl_s < 0:
            raise ValueError("sticky_ttl_s 不能为负")
        if not 0 <= self.min_detection_confidence <= 1:
            raise ValueError("min_detection_confidence 应在 [0, 1]")


@dataclass
class SeatMatch:
    """一条成功的「检测-座位」匹配。"""

    seat_id: str
    detection: Detection
    distance_m: float
    cost: float
    match_confidence: float

    @property
    def track_id(self) -> str | None:
        return self.detection.track_id

    def to_dict(self) -> dict[str, Any]:
        return {
            "seat_id": self.seat_id,
            "track_id": self.track_id,
            "confidence": self.match_confidence,
            "distance_m": self.distance_m,
            "cost": self.cost,
            "detection": self.detection.to_dict(),
        }


@dataclass
class MatchingResult:
    matches: list[SeatMatch] = field(default_factory=list)
    unmatched_detections: list[Detection] = field(default_factory=list)
    unmatched_seat_ids: list[str] = field(default_factory=list)
    timestamp: float = 0.0
    candidates_evaluated: int = 0

    @property
    def matched_seat_ids(self) -> set[str]:
        return {match.seat_id for match in self.matches}

    @property
    def matched_track_ids(self) -> set[str]:
        return {m.track_id for m in self.matches if m.track_id is not None}

    def by_seat(self) -> dict[str, SeatMatch]:
        return {match.seat_id: match for match in self.matches}

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "matches": [m.to_dict() for m in self.matches],
            "unmatched_detections": [d.to_dict() for d in self.unmatched_detections],
            "unmatched_seat_ids": list(self.unmatched_seat_ids),
            "candidates_evaluated": self.candidates_evaluated,
        }


def linear_sum_assignment(cost: np.ndarray) -> list[tuple[int, int]]:
    """最小代价分配（Hungarian / 最短增广路），支持矩形矩阵。

    返回 ``[(row, col), ...]``，数量为 min(rows, cols)。
    该实现不依赖 SciPy，适合部署在只装 numpy 的边缘盒子上。
    """
    c = np.asarray(cost, dtype=np.float64)
    if c.ndim != 2:
        raise ValueError("cost 必须是二维矩阵")
    n, m = c.shape
    if n == 0 or m == 0:
        return []

    transposed = n > m
    if transposed:
        c = c.T
        n, m = m, n

    finite = c[np.isfinite(c)]
    if finite.size:
        big = max(float(np.max(np.abs(finite))) * 10.0, 1.0)
    else:
        big = _BIG
    c = np.where(np.isfinite(c), c, big)

    u = np.zeros(n + 1, dtype=np.float64)
    v = np.zeros(m + 1, dtype=np.float64)
    p = np.zeros(m + 1, dtype=np.int64)
    way = np.zeros(m + 1, dtype=np.int64)

    for i in range(1, n + 1):
        p[0] = i
        j0 = 0
        minv = np.full(m + 1, np.inf, dtype=np.float64)
        used = np.zeros(m + 1, dtype=bool)

        while True:
            used[j0] = True
            i0 = int(p[j0])
            cur = c[i0 - 1] - u[i0] - v[1:]
            free = ~used[1:]
            improve = free & (cur < minv[1:])
            if improve.any():
                minv[1:][improve] = cur[improve]
                way[1:][improve] = j0

            masked = np.where(free, minv[1:], np.inf)
            j1 = int(np.argmin(masked)) + 1
            delta = float(masked[j1 - 1])
            if not math.isfinite(delta):
                raise RuntimeError("分配问题不可解（代价矩阵异常）")

            used_idx = np.flatnonzero(used)
            u[p[used_idx]] += delta
            v[used_idx] -= delta
            minv[~used] -= delta

            j0 = j1
            if p[j0] == 0:
                break

        while True:
            j1 = int(way[j0])
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break

    pairs: list[tuple[int, int]] = []
    for j in range(1, m + 1):
        if p[j] != 0:
            i = int(p[j]) - 1
            col = j - 1
            if transposed:
                pairs.append((col, i))
            else:
                pairs.append((i, col))
    return pairs


class SeatMatcher:
    """将人体检测匹配到座位 ROI。"""

    def __init__(
        self,
        calibration: Calibration,
        seat_map: SeatMap,
        config: SeatMatcherConfig | None = None,
    ) -> None:
        self.calibration = calibration
        self.seat_map = seat_map
        self.config = config or SeatMatcherConfig()
        self._sticky: dict[str, tuple[str, float]] = {}
        self._last_now: float | None = None

    # -- sticky 历史 --------------------------------------------------
    def _sticky_for(self, track_id: str, now: float) -> tuple[str, float] | None:
        item = self._sticky.get(track_id)
        if item is None:
            return None
        seat_id, seen_at = item
        if now - seen_at > self.config.sticky_ttl_s:
            self._sticky.pop(track_id, None)
            return None
        if seat_id not in self.seat_map:
            self._sticky.pop(track_id, None)
            return None
        return seat_id, seen_at

    def _prune_sticky(self, now: float) -> None:
        ttl = self.config.sticky_ttl_s
        expired = [track for track, (_, seen) in self._sticky.items() if now - seen > ttl]
        for track in expired:
            self._sticky.pop(track, None)

    def reset(self) -> None:
        self._sticky.clear()
        self._last_now = None

    # -- 匹配 ---------------------------------------------------------
    def match(
        self,
        detections: Iterable[Detection | Mapping[str, Any]],
        *,
        now: float | None = None,
    ) -> MatchingResult:
        now = time.monotonic() if now is None else float(now)
        self._last_now = now
        self._prune_sticky(now)

        parsed: list[Detection] = []
        for item in detections:
            det = item if isinstance(item, Detection) else Detection.from_dict(item)
            if det.confidence < self.config.min_detection_confidence:
                continue
            parsed.append(det)

        # 同一 track 只保留置信度最高的检测，避免一个轨迹同时占两个座。
        duplicates: list[Detection] = []
        if self.config.deduplicate_tracks:
            best_by_track: dict[str, Detection] = {}
            no_track: list[Detection] = []
            for det in parsed:
                if det.track_id is None:
                    no_track.append(det)
                    continue
                old = best_by_track.get(det.track_id)
                if old is None or det.confidence > old.confidence:
                    if old is not None:
                        duplicates.append(old)
                    best_by_track[det.track_id] = det
                else:
                    duplicates.append(det)
            parsed = no_track + list(best_by_track.values())

        seats = [s for s in self.seat_map if s.enabled]
        n_det = len(parsed)
        n_seat = len(seats)
        if n_det == 0:
            return MatchingResult(
                unmatched_detections=[],
                unmatched_seat_ids=[s.seat_id for s in seats],
                timestamp=now,
                candidates_evaluated=0,
            )
        if n_seat == 0:
            return MatchingResult(
                unmatched_detections=parsed + duplicates,
                unmatched_seat_ids=[],
                timestamp=now,
                candidates_evaluated=0,
            )

        # 投影脚点到平面。
        anchors = np.stack([det.anchor_point for det in parsed], axis=0)
        plan_points = self.calibration.image_to_plan_points(anchors)

        cost = np.full((n_det, n_seat), _BIG, dtype=np.float64)
        distances = np.full((n_det, n_seat), np.inf, dtype=np.float64)
        gate = self.config.max_distance_m
        margin = self.config.roi_margin_m
        candidates = 0

        for i in range(n_det):
            if not np.isfinite(plan_points[i]).all():
                continue
            point = plan_points[i]
            track_id = parsed[i].track_id
            sticky = self._sticky_for(track_id, now) if track_id else None
            for j, seat in enumerate(seats):
                distance = seat.distance_to(point, margin_m=margin)
                if distance > gate:
                    continue
                candidates += 1
                raw_cost = distance / gate
                raw_cost += self.config.confidence_penalty * (1.0 - parsed[i].confidence)
                if sticky is not None and sticky[0] == seat.seat_id:
                    raw_cost -= self.config.sticky_bonus
                cost[i, j] = raw_cost
                distances[i, j] = distance

        # 增加「不匹配」虚拟行列，保证在门限内最大化匹配数量。
        # 右下角必须为 0：虚拟行可以落到虚拟列，表示“该座位/检测不匹配”。
        size = n_det + n_seat
        augmented = np.full((size, size), _BIG, dtype=np.float64)
        augmented[:n_det, :n_seat] = cost
        unmatched_cost = 1.5
        for i in range(n_det):
            augmented[i, n_seat + i] = unmatched_cost
        for j in range(n_seat):
            augmented[n_det + j, j] = 0.0
        augmented[n_det:, n_seat:] = 0.0

        pairs = linear_sum_assignment(augmented)
        assigned: list[tuple[int, int]] = []
        for i, j in pairs:
            if i < n_det and j < n_seat and cost[i, j] < _BIG / 2:
                assigned.append((i, j))
        assigned.sort(key=lambda pair: pair[1])

        matched_det_idx = {i for i, _ in assigned}
        matched_seat_idx = {j for _, j in assigned}
        matches: list[SeatMatch] = []
        for i, j in assigned:
            det = parsed[i]
            distance = float(distances[i, j])
            spatial = max(0.0, 1.0 - distance / gate)
            match_conf = det.confidence * (0.70 + 0.30 * spatial)
            match_conf = max(0.0, min(1.0, match_conf))
            matches.append(
                SeatMatch(
                    seat_id=seats[j].seat_id,
                    detection=det,
                    distance_m=distance,
                    cost=float(cost[i, j]),
                    match_confidence=match_conf,
                )
            )
            if det.track_id:
                self._sticky[det.track_id] = (seats[j].seat_id, now)

        unmatched_detections = [parsed[i] for i in range(n_det) if i not in matched_det_idx]
        unmatched_detections.extend(duplicates)
        unmatched_seats = [seats[j].seat_id for j in range(n_seat) if j not in matched_seat_idx]

        return MatchingResult(
            matches=matches,
            unmatched_detections=unmatched_detections,
            unmatched_seat_ids=unmatched_seats,
            timestamp=now,
            candidates_evaluated=candidates,
        )


# ---------------------------------------------------------------------------
# 兼容接口：现有 vision/pipeline.py 使用的像素坐标分配
# ---------------------------------------------------------------------------


def assign_seats(
    layout: Mapping[str, Any],
    points: Iterable[tuple[Any, Any]],
    max_distance: float = 150.0,
) -> dict[str, list[Any]]:
    """把 ``(track_id, 落脚点)`` 分配到座位（图像像素坐标）。

    与仓库原实现保持同一签名和返回结构：
    ``{seat_id: [track_id, ...]}``，只返回有人的座位。

    兼容规则：

    1. 有有效 polygon：先判断脚点是否落在多边形内；
    2. 未命中或无 polygon：在 ``max_distance`` 内按 ``center`` 兜底；
    3. ``polygon`` 和 ``center`` 至少提供一个，两者都没有才跳过座位。
       顶点不足 3 个的 polygon 视为“无 polygon”，仍可用 center 兜底。

    相比原版保留的增强：每个 track 只归属一个座位；同一座位多人时仍
    保留全部 track，占用取“或”，置信度由 pipeline 取最大值。

    ``layout`` 使用 ``config/seats.json`` 的格式；``points`` 为
    ``[(track_id, (x, y)), ...]``，坐标单位是原图像素。
    """
    if max_distance < 0:
        raise ValueError("max_distance 不能为负")
    seats = list(layout.get("seats") or [])
    if not seats:
        return {}
    materialized_points = list(points)
    if not materialized_points:
        return {}

    prepared: list[tuple[str, np.ndarray | None, np.ndarray, float]] = []
    for seat in seats:
        seat_id = str(seat.get("id", ""))
        if not seat_id:
            continue

        polygon = seat.get("polygon") or []
        poly: np.ndarray | None = None
        area = 0.0
        if len(polygon) >= 3:
            try:
                candidate = np.asarray(polygon, dtype=np.float64)
            except (TypeError, ValueError):
                candidate = None
            if (
                candidate is not None
                and candidate.ndim == 2
                and candidate.shape[1] == 2
                and np.isfinite(candidate).all()
            ):
                poly = candidate
                area = _polygon_area(candidate)

        center = seat.get("center")
        c: np.ndarray | None = None
        if center and len(center) >= 2:
            try:
                candidate_center = np.asarray(center[:2], dtype=np.float64).reshape(2)
            except (TypeError, ValueError):
                candidate_center = None
            if candidate_center is not None and np.isfinite(candidate_center).all():
                c = candidate_center
        if c is None and poly is not None:
            c = _polygon_centroid(poly)
        if c is None:
            continue
        prepared.append((seat_id, poly, c, area))
    if not prepared:
        return {}

    # (priority, distance, point_index, seat_index)
    candidates: list[tuple[int, float, int, int]] = []
    for point_index, item in enumerate(materialized_points):
        try:
            track_id, point = item
            p = _as_point(point)
        except (TypeError, ValueError):
            continue

        hits: list[tuple[float, float, int]] = []
        for seat_index, (_, poly, center, area) in enumerate(prepared):
            if poly is not None and point_in_polygon(p, poly):
                hits.append((area, float(np.linalg.norm(p - center)), seat_index))
        if hits:
            _, distance, seat_index = min(hits)
            candidates.append((0, distance, point_index, seat_index))
            continue

        best: tuple[float, float, int] | None = None
        for seat_index, (_, poly, center, _) in enumerate(prepared):
            center_distance = float(np.linalg.norm(p - center))
            if center_distance > max_distance:
                continue
            polygon_distance = (
                point_polygon_distance(p, poly) if poly is not None else float("inf")
            )
            score = (center_distance, polygon_distance, seat_index)
            if best is None or score[:2] < best[:2]:
                best = score
        if best is not None:
            candidates.append((1, best[0], point_index, best[2]))

    candidates.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    used_points: set[int] = set()
    assigned: dict[str, list[Any]] = {}
    for _, _, point_index, seat_index in candidates:
        if point_index in used_points:
            continue
        used_points.add(point_index)
        track_id = materialized_points[point_index][0]
        # 与上游约定一致：同一座位多人时保留全部 track，占用取“或”，
        # 置信度由 pipeline 取最大值。
        assigned.setdefault(prepared[seat_index][0], []).append(track_id)

    ordered: dict[str, list[Any]] = {}
    for seat in seats:
        seat_id = str(seat.get("id", ""))
        if seat_id in assigned:
            ordered[seat_id] = assigned[seat_id]
    return ordered


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _load_scene_config(path: str | Path) -> Mapping[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="座位标定与匹配工具")
    sub = parser.add_subparsers(dest="command", required=True)

    calibrate = sub.add_parser("calibrate", help="由配置中的对应点求单应矩阵")
    calibrate.add_argument("--config", required=True, help="场景 JSON 配置")
    calibrate.add_argument("--out", help="标定结果 JSON 输出路径")
    calibrate.add_argument("--threshold", type=float, default=0.10, help="RANSAC 阈值（米）")

    validate = sub.add_parser("validate", help="校验标定文件与座位图")
    validate.add_argument("--calibration", required=True)
    validate.add_argument("--seat-map", required=True)

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if args.command == "calibrate":
        config = _load_scene_config(args.config)
        camera = config.get("camera", {})
        camera = dict(camera)
        camera["ransac_threshold_m"] = args.threshold
        calibration = Calibration.from_config(camera)
        payload = calibration.to_dict()
        text = json.dumps(payload, ensure_ascii=False, indent=2)
        if args.out:
            Path(args.out).parent.mkdir(parents=True, exist_ok=True)
            Path(args.out).write_text(text, encoding="utf-8")
            print(
                f"标定完成: {args.out} | 内点 {calibration.inlier_count}/{calibration.point_count}"
                f" | RMSE {calibration.reprojection_rmse_m:.4f} m"
            )
        else:
            print(text)
        return 0

    if args.command == "validate":
        calibration = Calibration.load_json(args.calibration)
        seat_map = SeatMap.load_json(args.seat_map)
        print(
            f"标定 OK: {calibration.point_count} 点, 内点 {calibration.inlier_count}, "
            f"RMSE {calibration.reprojection_rmse_m:.4f} m"
        )
        print(f"座位 OK: {len(seat_map)} 个, 平面 {seat_map.plan_size}")
        return 0

    return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
