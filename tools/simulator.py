"""可复现的食堂场景模拟器（用于 demo 与准确率评测）。

注意：这是合成数据生成器，不是现场精度结论。它模拟了透视投影、脚点噪声、
漏检、遮挡丢帧、行人误检和轨迹 ID 跳变，用于回归测试算法 B 的映射与防抖
行为；现场准确率仍需用标注视频跑 ``tools/evaluate.py`` 的数据接口。
"""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

import numpy as np

from state_machine import StateMachineConfig
from vision.seat_mapping import Detection, SeatMap, SeatMatcherConfig

# 14 m x 9 m 的小食堂；12 张 4 人桌，共 48 个座位。
PLAN_SIZE = (14.0, 9.0)
IMAGE_SIZE = (1920, 1080)

# 真实相机：平面(米) -> 图像(像素)。仅模拟器/评测使用；线上只保存标定结果。
TRUE_PLAN_TO_IMAGE = np.array(
    [
        [95.0, 8.0, 300.0],
        [2.0, 88.0, 160.0],
        [0.008, 0.006, 1.0],
    ],
    dtype=np.float64,
)

TABLE_X = (2.5, 7.0, 11.5)
TABLE_Y = (1.4, 3.4, 5.4, 7.4)
TABLE_LENGTH = 2.0
TABLE_WIDTH = 0.8
SEATS_PER_SIDE = 2

TABLES: list[dict[str, Any]] = [
    {
        "id": f"T{row * len(TABLE_X) + col + 1:02d}",
        "center": [x, y],
        "length": TABLE_LENGTH,
        "width": TABLE_WIDTH,
        "rotation_deg": 0.0,
        "seats_per_side": SEATS_PER_SIDE,
    }
    for row, y in enumerate(TABLE_Y)
    for col, x in enumerate(TABLE_X)
]

CALIB_PLAN_POINTS = np.array(
    [
        [0.5, 0.5],
        [13.5, 0.5],
        [0.5, 8.5],
        [13.5, 8.5],
        [7.0, 0.5],
        [7.0, 8.5],
        [0.5, 4.5],
        [13.5, 4.5],
    ],
    dtype=np.float64,
)


def project_true(points: Any) -> np.ndarray:
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    homogeneous = np.concatenate([pts, np.ones((len(pts), 1))], axis=1)
    mapped = homogeneous @ TRUE_PLAN_TO_IMAGE.T
    return mapped[:, :2] / mapped[:, 2:3]


def build_seat_map() -> SeatMap:
    return SeatMap.from_tables(
        TABLES,
        plan_size=PLAN_SIZE,
        seat_defaults={"width": 0.50, "depth": 0.45, "gap": 0.06},
        name="demo-canteen",
    )


def build_true_calibration_points() -> tuple[np.ndarray, np.ndarray]:
    image_points = project_true(CALIB_PLAN_POINTS)
    return image_points, CALIB_PLAN_POINTS.copy()


def build_demo_config() -> dict[str, Any]:
    image_points, plan_points = build_true_calibration_points()
    correspondences = [
        {
            "image": [round(float(v), 2) for v in image],
            "plan": [float(v) for v in plan],
        }
        for image, plan in zip(image_points, plan_points)
    ]
    matcher = SeatMatcherConfig()
    state = StateMachineConfig()
    return {
        "camera": {
            "id": "CAM-CANTEEN-01",
            "image_size": list(IMAGE_SIZE),
            "plan_size": list(PLAN_SIZE),
            "correspondences": correspondences,
            "ransac_threshold_m": 0.10,
        },
        "seat_map": {
            "name": "demo-canteen",
            "plan_size": list(PLAN_SIZE),
            "seat_defaults": {"width": 0.50, "depth": 0.45, "gap": 0.06},
            "tables": TABLES,
        },
        "matcher": {
            "max_distance_m": matcher.max_distance_m,
            "roi_margin_m": matcher.roi_margin_m,
            "confidence_penalty": matcher.confidence_penalty,
            "sticky_bonus": matcher.sticky_bonus,
            "sticky_ttl_s": matcher.sticky_ttl_s,
            "min_detection_confidence": matcher.min_detection_confidence,
            "deduplicate_tracks": matcher.deduplicate_tracks,
        },
        "state_machine": {
            "enter_threshold": state.enter_threshold,
            "exit_threshold": state.exit_threshold,
            "enter_hold_s": state.enter_hold_s,
            "exit_hold_s": state.exit_hold_s,
            "min_dwell_s": state.min_dwell_s,
            "tau_occupied_s": state.tau_occupied_s,
            "tau_empty_s": state.tau_empty_s,
            "absence_confidence": state.absence_confidence,
            "stale_after_s": state.stale_after_s,
            "max_dt_s": state.max_dt_s,
            "initial_state": state.initial_state.value,
            "initial_score": state.initial_score,
        },
        "metadata": {
            "name": "demo-canteen-48-seats",
            "plan_unit": "meter",
            "description": "12 张 4 人桌，1920x1080 透视相机，合成标定点",
        },
    }


def write_demo_config(path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(build_demo_config(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


@dataclass(frozen=True)
class SimConfig:
    duration_s: float = 900.0
    fps: float = 2.0
    detect_prob: float = 0.96
    dropout_start_prob: float = 0.006
    dropout_mean_s: float = 1.4
    false_alarm_rate: float = 0.75
    pixel_noise_px: float = 2.0
    foot_noise_m: float = 0.055
    id_switch_prob: float = 0.01
    seed: int = 7

    def __post_init__(self) -> None:
        if self.duration_s <= 0 or self.fps <= 0:
            raise ValueError("duration_s / fps 必须大于 0")
        if not 0 <= self.detect_prob <= 1:
            raise ValueError("detect_prob 应在 [0, 1]")
        if self.false_alarm_rate < 0:
            raise ValueError("false_alarm_rate 不能为负")
        if self.pixel_noise_px < 0 or self.foot_noise_m < 0:
            raise ValueError("噪声参数不能为负")


@dataclass
class SimFrame:
    index: int
    now: float
    gt_occupied: np.ndarray
    detections: list[Detection]
    seated_detection_count: int
    walker_detection_count: int


class CanteenSimulator:
    """生成逐帧占用真值 + Algorithm A 风格检测。"""

    def __init__(
        self,
        seat_map: SeatMap | None = None,
        config: SimConfig | None = None,
        *,
        true_h: np.ndarray | None = None,
    ) -> None:
        self.seat_map = seat_map or build_seat_map()
        self.config = config or SimConfig()
        self.true_h = np.asarray(true_h if true_h is not None else TRUE_PLAN_TO_IMAGE, float)
        self.rng = np.random.default_rng(self.config.seed)
        self.seats = list(self.seat_map)
        self.seat_ids = [seat.seat_id for seat in self.seats]
        self.n_seats = len(self.seats)
        self.frames = int(round(self.config.duration_s * self.config.fps))
        if self.frames <= 0:
            raise ValueError("模拟帧数必须大于 0")
        self.times = np.arange(self.frames, dtype=np.float64) / self.config.fps

        self.centers = np.stack([seat.center for seat in self.seats], axis=0)
        self.image_centers = project_true(self.centers)
        self.px_per_m = np.array(
            [self._local_scale(center) for center in self.centers], dtype=np.float64
        )

        self.gt = np.zeros((self.frames, self.n_seats), dtype=bool)
        self.occupant_track = np.full((self.frames, self.n_seats), None, dtype=object)
        self.intervals: list[list[tuple[float, float, str]]] = [
            [] for _ in range(self.n_seats)
        ]
        self._build_timeline()
        self._dropout_until = np.zeros(self.n_seats, dtype=np.float64)

    # -- 场景/透视 -----------------------------------------------------
    def _local_scale(self, plan_point: np.ndarray) -> float:
        a = project_true(plan_point.reshape(1, 2))[0]
        b = project_true((plan_point + np.array([1.0, 0.0])).reshape(1, 2))[0]
        return float(np.linalg.norm(b - a))

    def _project(self, points: np.ndarray) -> np.ndarray:
        homogeneous = np.concatenate(
            [points, np.ones((len(points), 1), dtype=np.float64)], axis=1
        )
        mapped = homogeneous @ self.true_h.T
        return mapped[:, :2] / mapped[:, 2:3]

    # -- 真值时间线 ---------------------------------------------------
    def _build_timeline(self) -> None:
        duration = self.config.duration_s
        fps = self.config.fps
        for j, seat in enumerate(self.seats):
            t = -float(self.rng.exponential(180.0))
            k = 0
            while t < duration:
                gap = float(self.rng.uniform(120.0, 320.0))
                t += gap
                if t >= duration:
                    break
                stay = float(self.rng.uniform(260.0, 760.0))
                end = min(duration, t + stay)
                track_id = f"P{j:02d}-{k}"
                self.intervals[j].append((t, end, track_id))
                i0 = max(0, int(math.floor(t * fps)))
                i1 = min(self.frames, int(math.ceil(end * fps)))
                if i1 > i0:
                    self.gt[i0:i1, j] = True
                    self.occupant_track[i0:i1, j] = track_id
                t = end
                k += 1

    # -- 逐帧生成 -----------------------------------------------------
    def frame(self, index: int) -> SimFrame:
        if not 0 <= index < self.frames:
            raise IndexError(index)
        now = float(self.times[index])
        detections: list[Detection] = []
        seated_count = 0
        walker_count = 0
        cfg = self.config

        for j in range(self.n_seats):
            if not self.gt[index, j]:
                continue
            if now < self._dropout_until[j]:
                continue
            if self.rng.random() < cfg.dropout_start_prob:
                self._dropout_until[j] = now + float(
                    self.rng.exponential(cfg.dropout_mean_s)
                )
                continue
            if self.rng.random() > cfg.detect_prob:
                continue

            foot_plan = self.centers[j] + self.rng.normal(0.0, cfg.foot_noise_m, 2)
            foot_image = self._project(foot_plan.reshape(1, 2))[0]
            if cfg.pixel_noise_px > 0:
                foot_image = foot_image + self.rng.normal(
                    0.0, cfg.pixel_noise_px, 2
                )
            scale = self.px_per_m[j]
            width = max(18.0, 0.52 * scale)
            height = max(36.0, 1.15 * scale)
            x1 = float(foot_image[0] - width / 2.0)
            x2 = float(foot_image[0] + width / 2.0)
            y1 = float(foot_image[1] - height)
            y2 = float(foot_image[1])

            track_id = self.occupant_track[index, j]
            if track_id is not None and self.rng.random() < cfg.id_switch_prob:
                track_id = f"{track_id}-sw{index}"
            conf = float(self.rng.uniform(0.84, 0.99))
            detections.append(
                Detection(
                    bbox=(x1, y1, x2, y2),
                    foot_point=(float(foot_image[0]), float(foot_image[1])),
                    track_id=str(track_id) if track_id else None,
                    confidence=conf,
                    metadata={
                        "gt_seat_id": self.seat_ids[j],
                        "seated": True,
                        "frame": index,
                    },
                )
            )
            seated_count += 1

        walkers = int(self.rng.poisson(cfg.false_alarm_rate))
        for k in range(walkers):
            if self.rng.random() < 0.45 and self.n_seats:
                # 站在某座位附近（可能引发误匹配），但通常偏离 ROI。
                j = int(self.rng.integers(0, self.n_seats))
                angle = float(self.rng.uniform(0, 2 * math.pi))
                radius = float(self.rng.uniform(0.45, 1.10))
                plan_point = self.centers[j] + radius * np.array(
                    [math.cos(angle), math.sin(angle)]
                )
            else:
                plan_point = np.array(
                    [
                        float(self.rng.uniform(0.2, PLAN_SIZE[0] - 0.2)),
                        float(self.rng.uniform(0.2, PLAN_SIZE[1] - 0.2)),
                    ]
                )
            plan_point[0] = np.clip(plan_point[0], 0.1, PLAN_SIZE[0] - 0.1)
            plan_point[1] = np.clip(plan_point[1], 0.1, PLAN_SIZE[1] - 0.1)
            foot_image = self._project(plan_point.reshape(1, 2))[0]
            if cfg.pixel_noise_px > 0:
                foot_image = foot_image + self.rng.normal(0.0, cfg.pixel_noise_px, 2)
            scale = self._local_scale(plan_point)
            width = max(16.0, 0.48 * scale)
            height = max(34.0, 1.05 * scale)
            detections.append(
                Detection(
                    bbox=(
                        float(foot_image[0] - width / 2),
                        float(foot_image[1] - height),
                        float(foot_image[0] + width / 2),
                        float(foot_image[1]),
                    ),
                    foot_point=(float(foot_image[0]), float(foot_image[1])),
                    track_id=f"W{index:05d}-{k}",
                    confidence=float(self.rng.uniform(0.55, 0.88)),
                    metadata={
                        "gt_seat_id": None,
                        "seated": False,
                        "frame": index,
                    },
                )
            )
            walker_count += 1

        return SimFrame(
            index=index,
            now=now,
            gt_occupied=self.gt[index].copy(),
            detections=detections,
            seated_detection_count=seated_count,
            walker_detection_count=walker_count,
        )

    def __iter__(self) -> Iterator[SimFrame]:
        for index in range(self.frames):
            yield self.frame(index)


def build_simulator(seed: int = 7, duration_s: float = 900.0, fps: float = 2.0) -> CanteenSimulator:
    return CanteenSimulator(
        build_seat_map(),
        SimConfig(seed=seed, duration_s=duration_s, fps=fps),
    )


def _main() -> int:  # pragma: no cover
    parser = argparse.ArgumentParser(description="生成演示配置")
    parser.add_argument("--out", default="configs/demo_canteen.json")
    args = parser.parse_args()
    path = write_demo_config(args.out)
    config = json.loads(path.read_text(encoding="utf-8"))
    print(f"已生成 {path}: {len(config['seat_map']['tables'])} 张桌子")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_main())
