#!/usr/bin/env python3
"""环境自检：Python、依赖、配置、端口、可选视觉依赖。"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.redact import mask_source  # noqa: E402

OK = "PASS"
WARN = "WARN"
FAIL = "FAIL"


def check_python(min_version: tuple[int, int] = (3, 11)) -> tuple[str, str]:
    if sys.version_info < min_version:
        return FAIL, f"Python {sys.version.split()[0]}，需要 >= {min_version[0]}.{min_version[1]}"
    if sys.version_info >= (3, 13):
        return WARN, f"Python {sys.version.split()[0]}，视觉依赖建议使用 3.11/3.12"
    return OK, f"Python {sys.version.split()[0]}"


def check_module(name: str, label: str, required: bool) -> tuple[str, str]:
    if importlib.util.find_spec(name) is not None:
        return OK, f"{label} 已安装"
    return (FAIL if required else WARN), f"{label} 未安装"


def check_port(port: int) -> tuple[str, str]:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        in_use = sock.connect_ex(("127.0.0.1", port)) == 0
    if in_use:
        return WARN, f"端口 {port} 已被占用，启动前请换端口"
    return OK, f"端口 {port} 可用"


def check_config(path: Path) -> tuple[str, str]:
    if not path.exists():
        return FAIL, f"座位配置不存在: {path}"
    try:
        layout = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        return FAIL, f"座位配置不是合法 JSON: {exc}"
    seats = layout.get("seats")
    if not isinstance(seats, list) or not seats:
        return FAIL, "座位配置里没有 seats"
    return OK, f"座位配置正常: {len(seats)} 个座位"


def check_writable(path: Path) -> tuple[str, str]:
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return FAIL, f"无法创建目录 {path}: {exc}"
    return (OK if os.access(path, os.W_OK) else FAIL), f"数据目录: {path}"


def main() -> int:
    parser = argparse.ArgumentParser(description="EmptySeatNavigation 环境自检")
    parser.add_argument("--config", default=str(ROOT / "config" / "seats.json"))
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    checks = [
        check_python(),
        check_module("fastapi", "fastapi", required=True),
        check_module("uvicorn", "uvicorn", required=True),
        check_module("httpx", "httpx（测试）", required=False),
        check_module("cv2", "opencv（视觉）", required=False),
        check_module("ultralytics", "ultralytics（视觉）", required=False),
        (OK, f"ffmpeg: {shutil.which('ffmpeg') or '未安装（假 RTSP 需要）'}"),
        check_config(Path(args.config)),
        check_writable(ROOT / "data"),
        check_port(args.port),
    ]

    failed = 0
    for status, message in checks:
        print(f"{status:4}  {message}")
        if status == FAIL:
            failed += 1

    print("")
    print("环境变量:")
    for key in ("SEAT_SOURCE", "SEAT_CONFIG", "STATE_FILE", "VIDEO_SOURCE", "VISION_FPS"):
        value = os.getenv(key)
        print(f"  {key}={mask_source(value) if value else '(未设置)'}")

    print("")
    if failed:
        print(f"结果: {failed} 项失败，请先修复再启动。")
        return 1
    print("结果: 必需项全部通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
