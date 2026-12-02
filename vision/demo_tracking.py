"""Draw person detections and tracking IDs on a recorded video."""

from __future__ import annotations

import argparse
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from .detector import YoloDetector
from .tracker import IoUTracker, Track


def draw_tracks(cv2, frame, tracks: list[Track]) -> None:
    height, width = frame.shape[:2]
    for track in tracks:
        det = track.det
        left = max(0, min(width - 1, round(det.x1)))
        right = max(0, min(width - 1, round(det.x2)))
        top = max(0, min(height - 1, round(det.y1)))
        bottom = max(0, min(height - 1, round(det.y2)))
        color = tuple(80 + (track.id * step) % 176 for step in (47, 97, 151))
        cv2.rectangle(frame, (left, top), (right, bottom), color, 2)
        label = f"ID {track.id}  {det.score:.2f}"
        (label_width, _), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 4)
        label_left = max(0, min(left, width - label_width - 2))
        origin = (label_left, min(height - 1, max(18, top - 6)))
        cv2.putText(frame, label, origin, cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 4, cv2.LINE_AA)
        cv2.putText(frame, label, origin, cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 1, cv2.LINE_AA)


def render_video(cv2, source: Path, output: Path, args: argparse.Namespace) -> int:
    capture = cv2.VideoCapture(str(source))
    writer = None
    try:
        if not capture.isOpened():
            raise RuntimeError(f"Cannot open input video: {source}")
        ok, frame = capture.read()
        if not ok:
            raise RuntimeError(f"Cannot read the first frame: {source}")

        fps = capture.get(cv2.CAP_PROP_FPS)
        if not math.isfinite(fps) or fps <= 0:
            fps = 25.0
        height, width = frame.shape[:2]
        detector = YoloDetector(model_path=args.model, conf=args.conf, device=args.device, imgsz=args.imgsz)
        tracker = IoUTracker(iou_threshold=args.iou_threshold, max_missing=args.max_missing)
        writer = cv2.VideoWriter(str(output), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height))
        if not writer.isOpened():
            raise RuntimeError(f"Cannot initialize MP4 writer: {output}")

        count = 0
        while ok:
            # 先找出这一帧的人体框，再沿用已有 ID 或分配新 ID。
            tracks = tracker.update(detector.detect(frame))
            draw_tracks(cv2, frame, tracks)
            writer.write(frame)
            count += 1
            if count % 100 == 0:
                print(f"Processed {count} frames", flush=True)
            if args.max_frames and count >= args.max_frames:
                break
            ok, frame = capture.read()
        return count
    finally:
        capture.release()
        if writer is not None:
            writer.release()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--video", required=True, type=Path, help="input video file")
    parser.add_argument("--out", type=Path, default=Path("data/tracking-demo.mp4"), help="output MP4 file")
    parser.add_argument("--model", default="yolov8n.pt", help="YOLO weights file or model name")
    parser.add_argument("--conf", type=float, default=0.35, help="detection confidence threshold")
    parser.add_argument("--imgsz", type=int, default=640, help="inference image size")
    parser.add_argument("--iou-threshold", type=float, default=0.25, help="tracking association threshold")
    parser.add_argument("--max-missing", type=int, default=10, help="frames a track can remain unmatched")
    parser.add_argument("--device", help="inference device, such as cpu or 0")
    parser.add_argument("--max-frames", type=int, default=0, help="maximum frames to process (0 = all)")
    args = parser.parse_args()

    if not args.video.is_file():
        parser.error(f"Input video file does not exist: {args.video}")
    if args.out.suffix.lower() != ".mp4":
        parser.error("--out must end in .mp4")
    if args.video.resolve() == args.out.resolve():
        parser.error("Input and output must be different files")
    if not 0.0 < args.conf <= 1.0:
        parser.error("--conf must be greater than 0 and at most 1")
    if args.max_frames < 0:
        parser.error("--max-frames must be 0 or greater")

    try:
        import cv2
    except ImportError:
        parser.exit(1, "OpenCV is required. Install vision/requirements-vision.txt.\n")

    try:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=args.out.parent) as temporary:
            rendered = Path(temporary) / "tracking.mp4"
            count = render_video(cv2, args.video, rendered, args)
            # 视频写完后再移到目标路径，避免输出半成品。
            rendered.replace(args.out)
    except (OSError, RuntimeError, ValueError, cv2.error) as exc:
        parser.exit(1, f"Error: {exc}\n")

    print(f"Wrote {count} frames to {args.out.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
