"""全局配置：优先读环境变量，其次用项目内默认值。

成员5（后端服务）维护。所有配置项都可以用环境变量覆盖，非法值不会让服务起不来：
读取失败时记录到 ``settings.errors`` 并回退到默认值，启动日志会打印一张配置表，
方便答辩现场排查"为什么没连上摄像头"。
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .redact import redact_source

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
FRONTEND_DIR = ROOT / "frontend"

SOURCE_CHOICES = ("mock", "file", "vision")
DETECTOR_CHOICES = ("auto", "mock", "yolo")
BACKEND_CHOICES = ("auto", "any", "ffmpeg", "gstreamer", "dshow", "msmf")


class Settings:
    """运行期配置，全部可通过环境变量覆盖。

    构造函数接受一个环境字典（默认 ``os.environ``），测试时可以直接传字典，
    不必污染进程环境。
    """

    def __init__(self, env: Mapping[str, str] | None = None) -> None:
        self.errors: list[str] = []
        self._env: Mapping[str, str] = env if env is not None else os.environ
        self.reload()

    # -- 解析工具 -----------------------------------------------------
    def _get(self, name: str) -> str | None:
        raw = self._env.get(name)
        if raw is None:
            return None
        value = raw.strip()
        return value or None

    def _str(self, name: str, default: str, *, choices: tuple[str, ...] | None = None,
             lower: bool = False) -> str:
        raw = self._get(name)
        if raw is None:
            return default
        value = raw.lower() if lower else raw
        if choices and value not in choices:
            self.errors.append(
                f"{name}={raw!r} 不在可选值 {list(choices)} 内，已回退为 {default!r}"
            )
            return default
        return value

    def _float(self, name: str, default: float, *,
               low: float | None = None, high: float | None = None) -> float:
        raw = self._get(name)
        if raw is None:
            return default
        try:
            value = float(raw)
        except ValueError:
            self.errors.append(f"{name}={raw!r} 不是数字，已回退为 {default}")
            return default
        if low is not None and value < low or high is not None and value > high:
            self.errors.append(
                f"{name}={raw!r} 超出范围 [{low}, {high}]，已回退为 {default}"
            )
            return default
        return value

    def _int(self, name: str, default: int, *,
             low: int | None = None, high: int | None = None) -> int:
        raw = self._get(name)
        if raw is None:
            return default
        try:
            value = int(raw)
        except ValueError:
            self.errors.append(f"{name}={raw!r} 不是整数，已回退为 {default}")
            return default
        if low is not None and value < low or high is not None and value > high:
            self.errors.append(
                f"{name}={raw!r} 超出范围 [{low}, {high}]，已回退为 {default}"
            )
            return default
        return value

    def _bool(self, name: str, default: bool) -> bool:
        raw = self._get(name)
        if raw is None:
            return default
        value = raw.lower()
        if value in ("1", "true", "yes", "on", "y"):
            return True
        if value in ("0", "false", "no", "off", "n"):
            return False
        self.errors.append(f"{name}={raw!r} 不是布尔值，已回退为 {default}")
        return default

    # -- 读取 ---------------------------------------------------------
    def reload(self) -> "Settings":
        """重新从环境变量读取（测试与 --reload 场景用）。"""
        self.errors = []

        # 数据源：mock（内置模拟器）| file（读 state.json）| vision（进程内跑视觉）
        self.source = self._str("SEAT_SOURCE", "mock", choices=SOURCE_CHOICES, lower=True)
        self.seat_config = Path(
            self._str("SEAT_CONFIG", str(CONFIG_DIR / "seats.json"))
        ).resolve()
        self.state_file = Path(
            self._str("STATE_FILE", str(DATA_DIR / "state.json"))
        ).resolve()
        self.camera_id = self._str("CAMERA_ID", "canteen-01")

        # 发布节奏
        self.push_interval = self._float("PUSH_INTERVAL", 0.5, low=0.05, high=10.0)

        # 视觉输入
        self.video_source = self._str("VIDEO_SOURCE", "0")
        self.video_backend = self._str(
            "VIDEO_BACKEND", "auto", choices=BACKEND_CHOICES, lower=True
        )
        self.video_loop = self._bool("VIDEO_LOOP", True)
        self.video_open_timeout_ms = self._int(
            "VIDEO_OPEN_TIMEOUT_MS", 8000, low=100, high=60000
        )
        self.video_read_timeout_ms = self._int(
            "VIDEO_READ_TIMEOUT_MS", 8000, low=100, high=60000
        )
        self.video_buffer_size = self._int("VIDEO_BUFFER_SIZE", 2, low=1, high=64)
        self.vision_fps = self._float("VISION_FPS", 5.0, low=0.2, high=30.0)
        self.vision_detector = self._str(
            "VISION_DETECTOR", "auto", choices=DETECTOR_CHOICES, lower=True
        )
        self.vision_model = self._str("VISION_MODEL", "yolov8n.pt")

        # 进程内推理的看门狗
        self.vision_restart_backoff = self._float(
            "VISION_RESTART_BACKOFF", 1.0, low=0.1, high=60.0
        )
        self.vision_backoff_max = self._float(
            "VISION_BACKOFF_MAX", 30.0, low=1.0, high=600.0
        )
        self.vision_stale_after = self._float(
            "VISION_STALE_AFTER", 5.0, low=0.5, high=300.0
        )
        self.file_stale_after = self._float("FILE_STALE_AFTER", 5.0, low=0.5, high=300.0)
        self.allow_mock_fallback = self._bool("ALLOW_MOCK_FALLBACK", True)

        # 状态缓存 + SSE
        self.history_size = self._int("HISTORY_SIZE", 600, low=1, high=100000)
        self.sse_heartbeat = self._float("SSE_HEARTBEAT", 15.0, low=1.0, high=300.0)
        self.sse_retry_ms = self._int("SSE_RETRY_MS", 3000, low=100, high=60000)
        self.sse_max_clients = self._int("SSE_MAX_CLIENTS", 64, low=1, high=4096)
        self.sse_queue_size = self._int("SSE_QUEUE_SIZE", 8, low=1, high=256)
        self.sse_replay_max = self._int("SSE_REPLAY_MAX", 20, low=0, high=1000)
        self.metrics_window = self._float("METRICS_WINDOW", 120.0, low=5.0, high=3600.0)

        # 服务本身
        self.cors_origins = self._str("CORS_ORIGINS", "*")
        self.host = self._str("HOST", "127.0.0.1")
        self.port = self._int("PORT", 8000, low=1, high=65535)
        self.reload_enabled = self._bool("RELOAD", False)
        self.log_level = self._str("LOG_LEVEL", "INFO").upper()
        return self

    # -- 派生属性 -----------------------------------------------------
    @property
    def cors_origin_list(self) -> list[str]:
        if self.cors_origins.strip() == "*":
            return ["*"]
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def video_source_value(self) -> str | int:
        """``VIDEO_SOURCE`` 的运行时形态：纯数字当摄像头序号，其余当路径/URL。"""
        raw = str(self.video_source)
        return int(raw) if raw.isdigit() else raw

    def describe(self) -> dict[str, Any]:
        """给启动日志 / ``/api/metrics`` 用的配置快照（不含敏感信息）。"""
        keys = (
            "source", "seat_config", "state_file", "camera_id", "push_interval",
            "video_source", "video_backend", "video_loop", "vision_fps",
            "vision_detector", "vision_model", "vision_stale_after",
            "file_stale_after", "history_size", "sse_heartbeat", "sse_max_clients",
            "sse_replay_max", "metrics_window", "cors_origins", "host", "port",
        )
        data: dict[str, Any] = {}
        for key in keys:
            value = getattr(self, key)
            if key == "video_source":
                # 这张表的两个出口（启动日志 / /api/metrics）都会被外部看到
                value = redact_source(value)
            data[key] = str(value) if isinstance(value, Path) else value
        data["errors"] = list(self.errors)
        return data

    def log_lines(self) -> list[str]:
        return [f"{key}={value}" for key, value in self.describe().items() if key != "errors"]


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
