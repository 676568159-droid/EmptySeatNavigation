"""Evaluate person detection and tracking on annotated data."""

from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

from .detector import PERSON_CLASS_ID, Detection, YoloDetector
from .tracker import IoUTracker, iou


def read_annotations(path: Path) -> dict[int, dict[int, Detection]]:
    frames: dict[int, dict[int, Detection]] = defaultdict(dict)
    columns = ["frame", "id", "x", "y", "w", "h"]
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != columns:
            raise ValueError(f"Expected CSV header: {','.join(columns)}")
        for row in reader:
            try:
                frame, person = int(row["frame"]), int(row["id"])
                x, y, width, height = (float(row[name]) for name in ("x", "y", "w", "h"))
                if frame < 1 or person < 0 or min(x, y) < 0 or min(width, height) <= 0:
                    raise ValueError
                if not all(math.isfinite(value) for value in (x + width, y + height, x, y)):
                    raise ValueError
                if person in frames[frame]:
                    raise ValueError
            except (ValueError, TypeError) as exc:
                raise ValueError(f"Invalid box, frame number, or duplicate ID at CSV line {reader.line_num}") from exc
            frames[frame][person] = Detection(x, y, x + width, y + height)
    if not frames:
        raise ValueError("Tracking annotations must contain at least one person box")
    return frames


def evaluate_detection(detector: YoloDetector, data: Path, split: str) -> dict:
    with TemporaryDirectory() as temporary:
        # AP 要比较不同置信度下的表现，先保留低置信度的候选框。
        metrics = detector.model.val(
            data=str(data.resolve()), split=split, classes=[PERSON_CLASS_ID],
            imgsz=detector.imgsz, conf=0.001, device=detector.device,
            workers=0, plots=False, rect=False, project=temporary,
        )
    counts = metrics.nt_per_class
    if len(counts) <= PERSON_CLASS_ID or counts[PERSON_CLASS_ID] == 0:
        raise ValueError(f"The {split} split contains no person annotations (class 0)")
    return {
        "split": split,
        "person_annotations": int(counts[PERSON_CLASS_ID]),
        "mAP50": float(metrics.box.map50),
        "mAP50_95": float(metrics.box.map),
    }


def evaluate_tracking(detector: YoloDetector, tracker: IoUTracker, video: Path, annotations: Path) -> dict:
    import cv2
    import numpy as np
    from trackeval.metrics import CLEAR

    truth = read_annotations(annotations)
    # TrackEval 要求连续编号。人工标注的 ID 和程序预测的 ID 各自编号。
    gt_indices: dict[int, int] = {}
    track_indices: dict[int, int] = {}
    gt_ids, tracker_ids, similarities = [], [], []
    capture = cv2.VideoCapture(str(video))
    try:
        if not capture.isOpened():
            raise ValueError(f"Cannot open video: {video}")
        while True:
            ok, image = capture.read()
            if not ok:
                break
            frame = len(gt_ids) + 1
            boxes = truth.get(frame, {})
            tracks = tracker.update(detector.detect(image))
            gt_ids.append(np.array([gt_indices.setdefault(person, len(gt_indices)) for person in boxes], dtype=int))
            tracker_ids.append(np.array([track_indices.setdefault(t.id, len(track_indices)) for t in tracks], dtype=int))
            scores = [iou(box, track.det) for box in boxes.values() for track in tracks]
            similarities.append(np.array(scores, dtype=float).reshape(len(boxes), len(tracks)))
    finally:
        capture.release()
    if len(gt_ids) < max(truth):
        raise ValueError(f"Annotations extend past the last decoded frame ({len(gt_ids)})")

    gt_count = sum(map(len, gt_ids))
    metric = CLEAR({"THRESHOLD": 0.5, "PRINT_CONFIG": False})
    result = metric.eval_sequence({
        "gt_ids": gt_ids,
        "tracker_ids": tracker_ids,
        "similarity_scores": similarities,
        "num_gt_ids": len(gt_indices),
        "num_tracker_ids": len(track_indices),
        "num_gt_dets": gt_count,
        "num_tracker_dets": sum(map(len, tracker_ids)),
        "num_timesteps": len(gt_ids),
    })
    fn, fp, switches = (int(result[key]) for key in ("CLR_FN", "CLR_FP", "IDSW"))
    return {
        "frames": len(gt_ids),
        "person_annotations": gt_count,
        "matching_iou": 0.5,
        "mota": 1.0 - (fn + fp + switches) / gt_count,
        "false_negatives": fn,
        "false_positives": fp,
        "id_switches": switches,
        "detection_conf": detector.conf,
        "tracking_iou_threshold": tracker.iou_threshold,
        "max_missing": tracker.max_missing,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--model", default="yolov8n.pt")
    shared.add_argument("--device", default="cpu")
    shared.add_argument("--imgsz", type=int, default=640)
    modes = parser.add_subparsers(dest="mode", required=True)
    detect = modes.add_parser("detect", parents=[shared], help="person mAP on a YOLO dataset")
    detect.add_argument("--data", type=Path, required=True)
    detect.add_argument("--split", choices=("val", "test"), default="val")
    track = modes.add_parser("track", parents=[shared], help="MOTA on one annotated video")
    track.add_argument("--video", type=Path, required=True)
    track.add_argument("--annotations", type=Path, required=True)
    track.add_argument("--conf", type=float, default=0.35)
    track.add_argument("--iou-threshold", type=float, default=0.25)
    track.add_argument("--max-missing", type=int, default=10)
    args = parser.parse_args()

    input_paths = (args.data,) if args.mode == "detect" else (args.video, args.annotations)
    for path in input_paths:
        if not path.is_file():
            parser.error(f"Input file does not exist: {path}")

    try:
        detector = YoloDetector(args.model, conf=getattr(args, "conf", 0.35), device=args.device, imgsz=args.imgsz)
        if args.mode == "detect":
            results = evaluate_detection(detector, args.data, args.split)
        else:
            tracker = IoUTracker(args.iou_threshold, args.max_missing)
            results = evaluate_tracking(detector, tracker, args.video, args.annotations)
    except ImportError as exc:
        parser.exit(1, f"Install vision/requirements-eval.txt. Missing dependency: {exc}\n")
    except (OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f"Error: {exc}\n")

    report = {"model": args.model, "imgsz": args.imgsz, "device": args.device, **results}
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
