"""人体检测器：默认 Mock，装好 ultralytics 后可切到 YOLO。

检测框坐标统一使用「原图像素坐标」，不做缩放。
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

PERSON_CLASS_ID = 0


@dataclass
class Detection:
    x1: float
    y1: float
    x2: float
    y2: float
    score: float = 1.0
    label: str = "person"

    @property
    def foot(self) -> tuple[float, float]:
        """落脚点：判断座位归属比框中心更准（人站在哪）。"""
        return ((self.x1 + self.x2) / 2.0, self.y2)

    @property
    def center(self) -> tuple[float, float]:
        return ((self.x1 + self.x2) / 2.0, (self.y1 + self.y2) / 2.0)


class BaseDetector:
    name = "base"

    def detect(self, frame=None) -> list[Detection]:  # noqa: ANN001
        raise NotImplementedError


class MockDetector(BaseDetector):
    """没有摄像头 / 没装模型时用：让一群「人」在座位之间走动。

    这样整条链路（检测 → 跟踪 → 座位归属 → 状态机）都能真实跑起来。
    """

    name = "mock"

    def __init__(self, layout: dict | None = None, count: int = 24, seed: int | None = None) -> None:
        self._rng = random.Random(seed)
        image = (layout or {}).get("image") or {}
        self._w = float(image.get("width", 1920))
        self._h = float(image.get("height", 1080))
        centers = [
            tuple(seat.get("center") or [self._w / 2, self._h / 2])
            for seat in (layout or {}).get("seats", [])
        ]
        if not centers:
            centers = [(self._w * self._rng.random(), self._h * self._rng.random()) for _ in range(12)]
        self._agents = []
        for i in range(min(count, max(6, len(centers)))):
            start = centers[self._rng.randrange(len(centers))]
            self._agents.append(
                {
                    "x": float(start[0]),
                    "y": float(start[1]),
                    "tx": float(start[0]),
                    "ty": float(start[1]),
                    "speed": self._rng.uniform(14.0, 34.0),
                    "phase": self._rng.uniform(0.0, 6.28),
                }
            )
        self._centers = centers

    def _pick_target(self, agent: dict) -> None:
        tx, ty = self._centers[self._rng.randrange(len(self._centers))]
        agent["tx"] = float(tx)
        agent["ty"] = float(ty)

    def detect(self, frame=None) -> list[Detection]:  # noqa: ANN001
        dets: list[Detection] = []
        for agent in self._agents:
            dx, dy = agent["tx"] - agent["x"], agent["ty"] - agent["y"]
            dist = math.hypot(dx, dy)
            if dist < 12.0:
                self._pick_target(agent)
            else:
                step = min(agent["speed"], dist)
                agent["x"] += dx / dist * step
                agent["y"] += dy / dist * step
            # 人形框：宽 86，高 216，落脚点即 agent 位置
            jitter = math.sin(agent["phase"] + agent["x"] * 0.01) * 4.0
            w, h = 86.0 + jitter, 216.0
            x, y = agent["x"], agent["y"]
            dets.append(Detection(x - w / 2, y - h, x + w / 2, y, score=0.92))
        return dets


class YoloDetector(BaseDetector):
    """ultralytics YOLO 人体检测（class 0 = person）。"""

    name = "yolo"

    def __init__(
        self,
        model_path: str = "yolov8n.pt",
        conf: float = 0.35,
        device: str | None = None,
        *,
        imgsz: int = 640,
    ) -> None:
        if not 0.0 <= conf <= 1.0:
            raise ValueError("Detection confidence must be between 0 and 1")
        if imgsz <= 0:
            raise ValueError("Inference image size must be positive")
        try:
            from ultralytics import YOLO
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "ultralytics not installed. Run: pip install -r vision/requirements-vision.txt"
            ) from exc
        self.model = YOLO(model_path)
        self.conf = conf
        self.device = device
        self.imgsz = imgsz

    def detect(self, frame=None) -> list[Detection]:  # noqa: ANN001
        if frame is None:
            raise ValueError("YoloDetector.detect requires a frame")
        results = self.model.predict(
            frame,
            imgsz=self.imgsz,
            conf=self.conf,
            classes=[PERSON_CLASS_ID],
            verbose=False,
            device=self.device,
        )
        dets: list[Detection] = []
        for result in results:
            boxes = getattr(result, "boxes", None)
            if boxes is None:
                continue
            for box in boxes:
                # 坐标是原图上的左上角和右下角，方便后续对照座位位置。
                x1, y1, x2, y2 = (float(v) for v in box.xyxy[0].tolist())
                dets.append(Detection(x1, y1, x2, y2, float(box.conf[0])))
        return dets
