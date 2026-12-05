"""场景装配与算法 B 对外流水线。

把标定、座位图、匹配器和状态机串成一个可直接被 Web 服务调用的对象：

    scene = load_scene("configs/demo_canteen.json")
    pipeline = SeatOccupancyPipeline(scene)
    payload = pipeline.process(detections, now=time.monotonic())

``payload`` 是 JSON 友好的字典，包含汇总、逐座位状态、状态变化事件和匹配
统计，可直接通过 WebSocket 广播。
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Iterable, Mapping

import numpy as np

from .state_machine import (
    SeatEvent,
    SeatStateTracker,
    StateMachineConfig,
)
from .seat_mapping import (
    Calibration,
    Detection,
    MatchingResult,
    SeatMap,
    SeatMatcher,
    SeatMatcherConfig,
)

LOGGER = logging.getLogger(__name__)


def _dataclass_from_mapping(cls: type, data: Mapping[str, Any] | None):
    if not data:
        return cls()
    allowed = {item.name for item in fields(cls)}
    filtered = {key: value for key, value in data.items() if key in allowed}
    unknown = set(data) - allowed
    if unknown:
        LOGGER.warning("%s 忽略未知配置项: %s", cls.__name__, sorted(unknown))
    return cls(**filtered)


@dataclass
class Scene:
    calibration: Calibration
    seat_map: SeatMap
    camera_id: str = "camera"
    matcher_config: SeatMatcherConfig = field(default_factory=SeatMatcherConfig)
    state_config: StateMachineConfig = field(default_factory=StateMachineConfig)
    metadata: dict[str, Any] = field(default_factory=dict)


def load_scene(path: str | Path) -> Scene:
    """读取场景 JSON，构造标定与座位图。"""
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    camera = dict(config.get("camera") or {})
    if not camera:
        raise ValueError("配置缺少 camera")
    calibration = Calibration.from_config(camera)

    seat_map_cfg = dict(config.get("seat_map") or {})
    if not seat_map_cfg:
        raise ValueError("配置缺少 seat_map")
    if seat_map_cfg.get("plan_size") is None and calibration.plan_size is not None:
        seat_map_cfg["plan_size"] = list(calibration.plan_size)
    seat_map = SeatMap.from_dict(seat_map_cfg)

    if (
        calibration.plan_size is not None
        and seat_map.plan_size is not None
        and (
            abs(calibration.plan_size[0] - seat_map.plan_size[0]) > 1e-6
            or abs(calibration.plan_size[1] - seat_map.plan_size[1]) > 1e-6
        )
    ):
        LOGGER.warning(
            "camera.plan_size=%s 与 seat_map.plan_size=%s 不一致，请确认单位均为米",
            calibration.plan_size,
            seat_map.plan_size,
        )

    return Scene(
        calibration=calibration,
        seat_map=seat_map,
        camera_id=str(camera.get("id", "camera")),
        matcher_config=_dataclass_from_mapping(
            SeatMatcherConfig, config.get("matcher")
        ),
        state_config=_dataclass_from_mapping(
            StateMachineConfig, config.get("state_machine")
        ),
        metadata=dict(config.get("metadata") or {}),
    )


class SeatOccupancyPipeline:
    """一帧检测 -> 座位状态。"""

    def __init__(self, scene: Scene) -> None:
        self.scene = scene
        self.matcher = SeatMatcher(
            scene.calibration, scene.seat_map, scene.matcher_config
        )
        self.tracker = SeatStateTracker(
            scene.seat_map.enabled_ids, scene.state_config
        )

    # -- 几何信息 -----------------------------------------------------
    def describe_seats(self) -> dict[str, Any]:
        """返回座位静态几何，供前端绘制平面图/画面叠加层（低频调用）。"""
        seats = []
        for seat in self.scene.seat_map:
            image_polygon = seat.image_polygon(self.scene.calibration)
            has_image_polygon = bool(np.isfinite(image_polygon).all())
            seats.append(
                {
                    "seat_id": seat.seat_id,
                    "label": seat.label or seat.seat_id,
                    "table_id": seat.table_id,
                    "side": seat.side,
                    "enabled": seat.enabled,
                    "center_plan": [round(float(v), 4) for v in seat.center],
                    "polygon_plan": [
                        [round(float(v), 4) for v in point] for point in seat.polygon
                    ],
                    "polygon_image": (
                        [
                            [round(float(v), 2) for v in point]
                            for point in image_polygon
                        ]
                        if has_image_polygon
                        else None
                    ),
                }
            )
        return {
            "camera_id": self.scene.camera_id,
            "plan_size": (
                list(self.scene.seat_map.plan_size)
                if self.scene.seat_map.plan_size
                else None
            ),
            "image_size": (
                list(self.scene.calibration.image_size)
                if self.scene.calibration.image_size
                else None
            ),
            "seats": seats,
        }

    # -- 主流程 -------------------------------------------------------
    def process(
        self,
        detections: Iterable[Detection | Mapping[str, Any]],
        *,
        now: float | None = None,
        observed_seat_ids: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        now = time.monotonic() if now is None else float(now)
        matching: MatchingResult = self.matcher.match(detections, now=now)
        events: list[SeatEvent] = self.tracker.update(
            matching.matches, now=now, observed_seat_ids=observed_seat_ids
        )
        snapshot = self.tracker.snapshot(now)
        snapshot["camera_id"] = self.scene.camera_id
        snapshot["matching"] = {
            "matched": len(matching.matches),
            "unmatched_detections": len(matching.unmatched_detections),
            "unmatched_seats": len(matching.unmatched_seat_ids),
            "candidates_evaluated": matching.candidates_evaluated,
        }
        snapshot["events"] = [event.to_dict() for event in events]
        return snapshot

    def tick(self, now: float | None = None) -> dict[str, Any]:
        """相机断流时调用，超时座位置 UNKNOWN。"""
        now = time.monotonic() if now is None else float(now)
        events = self.tracker.tick(now)
        snapshot = self.tracker.snapshot(now)
        snapshot["camera_id"] = self.scene.camera_id
        snapshot["events"] = [event.to_dict() for event in events]
        return snapshot

    def reset(self) -> None:
        self.matcher.reset()
        self.tracker.reset()
        for seat_id in self.scene.seat_map.enabled_ids:
            self.tracker.register(seat_id)


def build_pipeline(config_path: str | Path) -> SeatOccupancyPipeline:
    return SeatOccupancyPipeline(load_scene(config_path))
