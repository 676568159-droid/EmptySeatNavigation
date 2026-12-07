"""命令行启动器：``python -m backend`` / ``python -m backend.app.cli``。

为什么需要它（成员5）：骨架版要求手写
``uvicorn backend.app.main:app --reload --port 8000``，还要自己设
``SEAT_SOURCE`` / ``VIDEO_SOURCE`` 环境变量，答辩现场容易设错。这里把
「切数据源、指定视频、改端口」变成命令行参数，参数优先级高于环境变量。

示例::

    python -m backend                                  # 模拟数据，127.0.0.1:8000
    python -m backend --source file                    # 读 data/state.json
    python -m backend --source vision --video rtsp://10.0.0.2/live --detector yolo
    python -m backend --host 0.0.0.0 --port 8080 --reload
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

ENV_FLAGS = {
    "source": "SEAT_SOURCE",
    "video": "VIDEO_SOURCE",
    "detector": "VISION_DETECTOR",
    "fps": "VISION_FPS",
    "host": "HOST",
    "port": "PORT",
    "log_level": "LOG_LEVEL",
    "sse_max_clients": "SSE_MAX_CLIENTS",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m backend",
        description="食堂空位实时导航后端（FastAPI + SSE）",
    )
    parser.add_argument(
        "--source", choices=("mock", "file", "vision"),
        help="数据源：mock 模拟 / file 读 state.json / vision 进程内推理",
    )
    parser.add_argument("--video", help="摄像头序号、视频文件或 RTSP 地址（vision 模式用）")
    parser.add_argument("--detector", choices=("auto", "mock", "yolo"), help="检测器")
    parser.add_argument("--fps", type=float, help="推理帧率，默认 5")
    parser.add_argument("--host", help="监听地址，默认 127.0.0.1（大屏要同网段访问就 0.0.0.0）")
    parser.add_argument("--port", type=int, help="监听端口，默认 8000")
    parser.add_argument("--reload", action="store_true", help="开发模式热重载")
    parser.add_argument("--log-level", help="日志级别，默认 INFO")
    parser.add_argument("--sse-max-clients", type=int, help="SSE 并发连接上限")
    return parser


def apply_args(args: argparse.Namespace) -> None:
    """把命令行参数写回环境变量，让 ``Settings`` 统一读取。"""
    for attr, env_name in ENV_FLAGS.items():
        value = getattr(args, attr, None)
        if value is None:
            continue
        os.environ[env_name] = str(value)
    if args.reload:
        os.environ["RELOAD"] = "1"


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    apply_args(args)

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

    try:
        import uvicorn
    except ImportError:
        parser.error(
            "uvicorn 未安装。请先执行：pip install -r backend/requirements.txt"
        )

    from .config import settings  # 参数写入之后再导入，读到的是最终配置

    if args.reload and args.source in (None, "vision"):
        print(
            "[warn] --reload + vision 模式下热重载会重启推理线程，演示时建议关掉 --reload",
            file=sys.stderr,
        )

    print(f"[info] starting backend: source={settings.source} host={settings.host} port={settings.port}")
    uvicorn.run(
        "backend.app.main:app",
        host=settings.host,
        port=settings.port,
        reload=bool(args.reload),
        log_level=settings.log_level.lower(),
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
