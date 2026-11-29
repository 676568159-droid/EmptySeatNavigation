"""全局配置：优先读环境变量，其次用项目内默认值。"""

from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
FRONTEND_DIR = ROOT / "frontend"


class Settings:
    """运行期配置，全部可通过环境变量覆盖。"""

    def __init__(self) -> None:
        # 数据源：mock（内置模拟器）| file（读 state.json）| vision（进程内跑视觉）
        self.source = os.getenv("SEAT_SOURCE", "mock").strip().lower()
        self.seat_config = Path(os.getenv("SEAT_CONFIG", str(CONFIG_DIR / "seats.json"))).resolve()
        self.state_file = Path(os.getenv("STATE_FILE", str(DATA_DIR / "state.json"))).resolve()
        self.camera_id = os.getenv("CAMERA_ID", "canteen-01")
        self.push_interval = float(os.getenv("PUSH_INTERVAL", "0.5"))
        self.video_source = os.getenv("VIDEO_SOURCE", "0")
        self.vision_fps = float(os.getenv("VISION_FPS", "5"))


settings = Settings()


def load_layout(path: Path | None = None) -> dict:
    """读取座位布局配置（画面尺寸 + 座位多边形）。"""
    p = Path(path or settings.seat_config)
    if not p.exists():
        raise FileNotFoundError(
            "seat config not found: " + str(p) + "  (run: python tools/gen_seats.py)"
        )
    layout = json.loads(p.read_text(encoding="utf-8-sig"))
    layout.setdefault("cameraId", settings.camera_id)
    layout.setdefault("seats", [])
    layout.setdefault("image", {"width": 1920, "height": 1080})
    return layout
