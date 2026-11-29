"""离线跑视频，把座位状态写到 data/state.json。

用法（项目根目录）：
    python vision/run_video.py --video data/raw/demo.mp4 --fps 5
    python vision/run_video.py --mock --fps 5          # 不需要视频，验证链路

后端配合：
    $env:SEAT_SOURCE = "file"
    python -m uvicorn backend.app.main:app --port 8000
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.snapshot import build_snapshot  # noqa: E402
from vision.detector import MockDetector, YoloDetector  # noqa: E402
from vision.pipeline import CanteenPipeline  # noqa: E402


def load_layout(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_state(path: Path, snapshot: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run seat occupancy pipeline on a video file")
    parser.add_argument("--video", default="0", help="video file or camera index (default: 0)")
    parser.add_argument("--config", default="config/seats.json")
    parser.add_argument("--out", default="data/state.json")
    parser.add_argument("--fps", type=float, default=5.0)
    parser.add_argument("--model", default="yolov8n.pt")
    parser.add_argument("--mock", action="store_true", help="use MockDetector (no model needed)")
    parser.add_argument("--max-frames", type=int, default=0, help="0 = unlimited")
    args = parser.parse_args()

    layout = load_layout(Path(args.config))
    detector = MockDetector(layout) if args.mock else YoloDetector(args.model)
    pipe = CanteenPipeline(layout, fps=args.fps, detector=detector)
    out = Path(args.out)

    video = int(args.video) if str(args.video).isdigit() else args.video
    if args.mock:
        while True:
            raw = pipe.process_frame(None)
            write_state(out, build_snapshot(layout, raw["states"], ts=raw["ts"], source="vision"))
            time.sleep(max(0.0, 1.0 / args.fps))
        return 0

    import cv2

    cap = cv2.VideoCapture(video)
    if not cap.isOpened():
        print("ERROR: cannot open video source:", video)
        return 1

    interval = 1.0 / args.fps
    frame_idx = 0
    try:
        while True:
            t0 = time.time()
            ok, frame = cap.read()
            if not ok:
                break
            frame_idx += 1
            raw = pipe.process_frame(frame)
            write_state(out, build_snapshot(layout, raw["states"], ts=raw["ts"], source="vision"))
            if frame_idx % 30 == 0:
                print("frames:", frame_idx, "people:", raw["people"], "->", out)
            if args.max_frames and frame_idx >= args.max_frames:
                break
            delay = interval - (time.time() - t0)
            if delay > 0:
                time.sleep(delay)
    finally:
        cap.release()
    print("done, frames:", frame_idx)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
