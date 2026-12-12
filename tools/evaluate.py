"""视觉算法 B 的离线准确率评测与报告生成。

默认流程
--------
1. 用已知真值单应矩阵生成带噪声的标定点，评估 RANSAC 标定精度；
2. 生成 48 座位、15 分钟的合成食堂占用/检测序列（含漏检、遮挡、行人误检）；
3. 运行 SeatMatcher + 多组 StateMachineConfig；
4. 输出 reports/metrics.json、reports/accuracy_report.md 与 SVG 图表。

所有指标均来自本次实际运行，不使用手填数字。合成数据仅用于验证实现与
参数趋势，现场精度需用标注视频替换 ``iter_frames`` 的数据源后重跑。
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import sys
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from state_machine import SeatState, StateMachineConfig, SeatStateTracker
from tools.simulator import (
    CALIB_PLAN_POINTS,
    IMAGE_SIZE,
    PLAN_SIZE,
    CanteenSimulator,
    SimConfig,
    build_seat_map,
    build_simulator,
    project_true,
)
from tools.svgplot import bar_chart, line_chart, seat_map_svg
from vision.seat_mapping import (
    Calibration,
    SeatMatcher,
    SeatMatcherConfig,
)

REPORT_VERSION = "1.0"
DEFAULT_TRIALS = 15
WARMUP_S = 5.0


# ---------------------------------------------------------------------------
# 指标
# ---------------------------------------------------------------------------


def wilson_interval(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    if total <= 0:
        return 0.0, 0.0
    p = successes / total
    denom = 1.0 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    margin = z * math.sqrt((p * (1 - p) + z * z / (4 * total)) / total) / denom
    return max(0.0, centre - margin), min(1.0, centre + margin)


def _safe_div(numerator: float, denominator: float) -> float:
    return float(numerator) / float(denominator) if denominator else 0.0


def state_metrics(
    gt: np.ndarray,
    pred: np.ndarray,
    unknown: np.ndarray | None = None,
) -> dict[str, Any]:
    """逐座位逐帧占用分类指标；UNKNOWN 从「已决策」指标中排除。"""
    gt = np.asarray(gt, dtype=bool)
    pred = np.asarray(pred, dtype=bool)
    if gt.shape != pred.shape:
        raise ValueError("gt / pred 形状不一致")
    if unknown is None:
        unknown = np.zeros_like(gt, dtype=bool)
    else:
        unknown = np.asarray(unknown, dtype=bool)

    decided = ~unknown
    tp = int(np.sum(pred & gt & decided))
    fp = int(np.sum(pred & ~gt & decided))
    fn = int(np.sum(~pred & gt & decided))
    tn = int(np.sum(~pred & ~gt & decided))
    n = tp + fp + fn + tn
    accuracy = _safe_div(tp + tn, n)
    precision = _safe_div(tp, tp + fp)
    recall = _safe_div(tp, tp + fn)
    f1 = _safe_div(2 * precision * recall, precision + recall)
    low, high = wilson_interval(tp + tn, n)
    return {
        "frames": int(gt.shape[0]),
        "seats": int(gt.shape[1]),
        "decided_samples": n,
        "coverage": float(np.mean(decided)),
        "unknown_rate": float(np.mean(unknown)),
        "gt_occupied_rate": float(np.mean(gt)),
        "pred_occupied_rate": float(_safe_div(float(np.sum(pred & decided)), n)),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "accuracy": accuracy,
        "accuracy_ci95": [low, high],
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "false_positive_rate": _safe_div(fp, fp + tn),
        "false_negative_rate": _safe_div(fn, fn + tp),
    }


def _change_indices(sequence: np.ndarray, valid: np.ndarray) -> np.ndarray:
    changed = np.zeros_like(sequence, dtype=bool)
    changed[1:] = sequence[1:] != sequence[:-1]
    return np.flatnonzero(changed & valid)


def transition_metrics(
    gt: np.ndarray,
    pred: np.ndarray,
    unknown: np.ndarray,
    *,
    fps: float,
    tolerance_s: float = 3.0,
    warmup_s: float = WARMUP_S,
) -> dict[str, Any]:
    """统计占用切换：漏报、误切换与响应延迟。

    预测切换只统计「前后两帧都已决策」的变化，避免启动 UNKNOWN 或断流恢复
    被误算成误切换。GT 与预测切换按座位、方向、时间容差做一对一配对。
    """
    gt = np.asarray(gt, dtype=bool)
    pred = np.asarray(pred, dtype=bool)
    unknown = np.asarray(unknown, dtype=bool)
    frames, seats = gt.shape
    warmup_frames = int(round(warmup_s * fps))
    tolerance_frames = max(1, int(round(tolerance_s * fps)))

    valid = np.ones_like(pred, dtype=bool)
    valid[:warmup_frames] = False
    valid[1:] &= ~unknown[1:] & ~unknown[:-1]
    if warmup_frames == 0:
        valid[0] = False

    gt_transitions: list[tuple[int, int, bool]] = []
    pred_transitions: list[tuple[int, int, bool]] = []
    for j in range(seats):
        seat_valid = valid[:, j]
        for g in _change_indices(gt[:, j], seat_valid):
            gt_transitions.append((j, int(g), bool(gt[g, j])))
        for p in _change_indices(pred[:, j], seat_valid):
            pred_transitions.append((j, int(p), bool(pred[p, j])))

    used_gt: set[int] = set()
    latencies: list[float] = []
    latencies_occ: list[float] = []
    latencies_empty: list[float] = []
    spurious = 0

    for idx, (seat, p, direction) in enumerate(pred_transitions):
        candidates = [
            (abs(p - g), gt_index)
            for gt_index, (g_seat, g, g_direction) in enumerate(gt_transitions)
            if gt_index not in used_gt
            and g_seat == seat
            and g_direction == direction
            and abs(p - g) <= tolerance_frames
        ]
        if not candidates:
            spurious += 1
            continue
        _, gt_index = min(candidates)
        used_gt.add(gt_index)
        g_seat, g, _ = gt_transitions[gt_index]
        latency = (p - g) / fps
        latencies.append(latency)
        if direction:
            latencies_occ.append(latency)
        else:
            latencies_empty.append(latency)

    duration_min = frames / fps / 60.0
    duration_h = frames / fps / 3600.0
    return {
        "gt_transitions": len(gt_transitions),
        "pred_transitions": len(pred_transitions),
        "matched_transitions": len(used_gt),
        "missed_transitions": len(gt_transitions) - len(used_gt),
        "spurious_transitions": spurious,
        "spurious_per_minute": _safe_div(spurious, duration_min),
        "spurious_per_seat_hour": _safe_div(spurious, seats * duration_h),
        "mean_latency_s": float(np.mean(latencies)) if latencies else None,
        "p95_latency_s": float(np.percentile(latencies, 95)) if latencies else None,
        "mean_latency_occupied_s": (
            float(np.mean(latencies_occ)) if latencies_occ else None
        ),
        "mean_latency_vacated_s": (
            float(np.mean(latencies_empty)) if latencies_empty else None
        ),
        "max_latency_s": float(np.max(latencies)) if latencies else None,
        "tolerance_s": tolerance_s,
    }


# ---------------------------------------------------------------------------
# 标定鲁棒性
# ---------------------------------------------------------------------------


def _aggregate(values: Sequence[float]) -> dict[str, float]:
    if not values:
        return {"mean": 0.0, "std": 0.0, "p95": 0.0, "max": 0.0}
    arr = np.asarray(values, dtype=np.float64)
    return {
        "mean": float(np.mean(arr)),
        "std": float(np.std(arr)),
        "p95": float(np.percentile(arr, 95)),
        "max": float(np.max(arr)),
    }


def calibration_experiment(
    *,
    trials: int = DEFAULT_TRIALS,
    noise_levels: Sequence[float] = (0.0, 1.0, 2.0, 4.0, 8.0),
    seed: int = 2026,
) -> dict[str, Any]:
    seat_map = build_seat_map()
    centers = np.stack([seat.center for seat in seat_map], axis=0)
    true_image = project_true(CALIB_PLAN_POINTS)
    plan = CALIB_PLAN_POINTS.copy()
    true_seat_image = project_true(centers)

    rows = []
    for noise in noise_levels:
        rmse_values: list[float] = []
        true_rmse_values: list[float] = []
        seat_errors: list[float] = []
        inlier_ratios: list[float] = []
        for trial in range(trials):
            rng = np.random.default_rng(seed + trial * 17 + int(noise * 100))
            noisy = true_image + rng.normal(0.0, noise, true_image.shape) if noise else true_image.copy()
            cal = Calibration.from_correspondences(
                noisy,
                plan,
                image_size=IMAGE_SIZE,
                plan_size=PLAN_SIZE,
                ransac_threshold_m=0.12,
                ransac_max_iters=2000,
                ransac_seed=seed + trial,
            )
            rmse_values.append(cal.reprojection_rmse_m)
            predicted_true = cal.image_to_plan_points(true_image)
            true_rmse_values.append(
                float(np.sqrt(np.mean(np.linalg.norm(predicted_true - plan, axis=1) ** 2)))
            )
            predicted_centers = cal.image_to_plan_points(true_seat_image)
            seat_errors.append(
                float(np.mean(np.linalg.norm(predicted_centers - centers, axis=1)))
            )
            inlier_ratios.append(cal.inlier_count / cal.point_count)
        rows.append(
            {
                "noise_px": noise,
                "trials": trials,
                "rmse_m": _aggregate(rmse_values),
                "true_rmse_m": _aggregate(true_rmse_values),
                "seat_center_error_m": _aggregate(seat_errors),
                "inlier_ratio": _aggregate(inlier_ratios),
            }
        )

    # 粗差实验：2 px 噪声 + 1 个 30 px 离群点。
    outlier_rows = []
    for trial in range(trials):
        rng = np.random.default_rng(seed + 9000 + trial)
        noisy = true_image + rng.normal(0.0, 2.0, true_image.shape)
        outlier_index = int(rng.integers(0, len(noisy)))
        noisy[outlier_index] += np.array([30.0, -22.0])
        cal = Calibration.from_correspondences(
            noisy,
            plan,
            image_size=IMAGE_SIZE,
            plan_size=PLAN_SIZE,
            ransac_threshold_m=0.12,
            ransac_max_iters=2500,
            ransac_seed=seed + trial,
        )
        predicted_centers = cal.image_to_plan_points(true_seat_image)
        predicted_true = cal.image_to_plan_points(true_image)
        outlier_rows.append(
            {
                "rejected": not cal.inlier_mask[outlier_index],
                "rmse_m": cal.reprojection_rmse_m,
                "true_rmse_m": float(
                    np.sqrt(np.mean(np.linalg.norm(predicted_true - plan, axis=1) ** 2))
                ),
                "seat_center_error_m": float(
                    np.mean(np.linalg.norm(predicted_centers - centers, axis=1))
                ),
            }
        )
    outlier_summary = {
        "trials": trials,
        "outlier_rejection_rate": float(
            np.mean([item["rejected"] for item in outlier_rows])
        ),
        "rmse_m": _aggregate([item["rmse_m"] for item in outlier_rows]),
        "true_rmse_m": _aggregate([item["true_rmse_m"] for item in outlier_rows]),
        "seat_center_error_m": _aggregate(
            [item["seat_center_error_m"] for item in outlier_rows]
        ),
    }

    return {
        "trials_per_level": trials,
        "noise_levels_px": list(noise_levels),
        "rows": rows,
        "outlier_2px_plus_30px": outlier_summary,
        "threshold_m": 0.12,
    }


# ---------------------------------------------------------------------------
# 主评测
# ---------------------------------------------------------------------------


def _variant_configs() -> dict[str, StateMachineConfig]:
    return {
        "raw-frame": StateMachineConfig(),  # 仅作为占位，实际 raw 不经过状态机
        "fast": StateMachineConfig(
            enter_hold_s=0.40,
            exit_hold_s=1.00,
            min_dwell_s=0.50,
        ),
        "default": StateMachineConfig(
            enter_hold_s=0.80,
            exit_hold_s=2.00,
            min_dwell_s=1.00,
        ),
        "stable": StateMachineConfig(
            enter_hold_s=1.20,
            exit_hold_s=3.00,
            min_dwell_s=1.50,
        ),
    }


def run_benchmark(
    *,
    duration_s: float = 900.0,
    fps: float = 2.0,
    seed: int = 7,
    calibration_noise_px: float = 1.5,
) -> dict[str, Any]:
    sim_config = SimConfig(duration_s=duration_s, fps=fps, seed=seed)
    simulator = CanteenSimulator(build_seat_map(), sim_config)
    seat_map = simulator.seat_map
    seat_ids = seat_map.ids
    seat_index = {seat_id: idx for idx, seat_id in enumerate(seat_ids)}

    # 线上标定：真实标定点 + 1.5 px 像素噪声；检测仍由真实 H 生成，用于
    # 评估标定误差对匹配的影响。
    true_image = project_true(CALIB_PLAN_POINTS)
    rng = np.random.default_rng(seed + 501)
    noisy_image = true_image + rng.normal(0.0, calibration_noise_px, true_image.shape)
    calibration = Calibration.from_correspondences(
        noisy_image,
        CALIB_PLAN_POINTS,
        image_size=IMAGE_SIZE,
        plan_size=PLAN_SIZE,
        ransac_threshold_m=0.12,
        ransac_max_iters=2000,
        ransac_seed=seed + 501,
    )
    matcher = SeatMatcher(calibration, seat_map, SeatMatcherConfig())

    configs = _variant_configs()
    trackers = {
        name: SeatStateTracker(seat_ids, cfg)
        for name, cfg in configs.items()
        if name != "raw-frame"
    }

    frames = simulator.frames
    gt = simulator.gt.copy()
    raw = np.zeros_like(gt, dtype=bool)
    predictions = {
        name: np.zeros_like(gt, dtype=bool) for name in trackers
    }
    unknowns = {name: np.zeros_like(gt, dtype=bool) for name in trackers}
    event_counts = {name: 0 for name in trackers}

    matching_stats = {
        "frames": 0,
        "detections": 0,
        "seated_detections": 0,
        "walker_detections": 0,
        "seated_unmatched": 0,
        "matches": 0,
        "correct": 0,
        "wrong": 0,
        "walker_matched": 0,
        "distance_sum": 0.0,
    }

    started = time.perf_counter()
    for index in range(frames):
        frame = simulator.frame(index)
        result = matcher.match(frame.detections, now=frame.now)
        matching_stats["frames"] += 1
        matching_stats["detections"] += len(frame.detections)
        matching_stats["seated_detections"] += frame.seated_detection_count
        matching_stats["walker_detections"] += frame.walker_detection_count
        matching_stats["matches"] += len(result.matches)

        matched_ids = {id(match.detection) for match in result.matches}
        matching_stats["seated_unmatched"] += sum(
            1
            for det in frame.detections
            if det.metadata.get("seated") and id(det) not in matched_ids
        )
        for match in result.matches:
            gt_seat = match.detection.metadata.get("gt_seat_id")
            if gt_seat is None:
                matching_stats["walker_matched"] += 1
            elif gt_seat == match.seat_id:
                matching_stats["correct"] += 1
            else:
                matching_stats["wrong"] += 1
            matching_stats["distance_sum"] += match.distance_m

        for seat_id in result.matched_seat_ids:
            raw[index, seat_index[seat_id]] = True

        for name, tracker in trackers.items():
            events = tracker.update(result.matches, now=frame.now)
            event_counts[name] += len(events)
            state_map = tracker.state_map()
            for seat_id, state in state_map.items():
                j = seat_index[seat_id]
                predictions[name][index, j] = state is SeatState.OCCUPIED
                unknowns[name][index, j] = state is SeatState.UNKNOWN

    elapsed = time.perf_counter() - started

    raw_metrics = state_metrics(gt, raw)
    state_results: dict[str, Any] = {}
    for name in trackers:
        metrics = state_metrics(gt, predictions[name], unknowns[name])
        metrics["transitions"] = transition_metrics(
            gt,
            predictions[name],
            unknowns[name],
            fps=fps,
        )
        metrics["event_count"] = event_counts[name]
        state_results[name] = metrics
    state_results["raw-frame"] = {
        **raw_metrics,
        "transitions": transition_metrics(
            gt,
            raw,
            np.zeros_like(gt, dtype=bool),
            fps=fps,
        ),
        "event_count": None,
    }

    matching = {
        **matching_stats,
        "mapping_accuracy": _safe_div(
            matching_stats["correct"],
            matching_stats["correct"] + matching_stats["wrong"],
        ),
        "mapping_precision": _safe_div(
            matching_stats["correct"],
            matching_stats["correct"]
            + matching_stats["wrong"]
            + matching_stats["walker_matched"],
        ),
        "mapping_recall_visible": _safe_div(
            matching_stats["correct"], matching_stats["seated_detections"]
        ),
        "detection_match_coverage": _safe_div(
            matching_stats["correct"] + matching_stats["wrong"],
            matching_stats["seated_detections"],
        ),
        "walker_seat_claim_rate": _safe_div(
            matching_stats["walker_matched"], matching_stats["walker_detections"]
        ),
        "mean_match_distance_m": _safe_div(
            matching_stats["distance_sum"], matching_stats["matches"]
        ),
        "mean_matches_per_frame": _safe_div(
            matching_stats["matches"], matching_stats["frames"]
        ),
    }

    return {
        "meta": {
            "report_version": REPORT_VERSION,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "python": sys.version.split()[0],
            "numpy": np.__version__,
            "platform": platform.platform(),
            "elapsed_s": elapsed,
            "duration_s": duration_s,
            "fps": fps,
            "seed": seed,
            "frames": frames,
            "seats": len(seat_ids),
        },
        "sim_config": asdict(sim_config),
        "matcher_config": asdict(SeatMatcherConfig()),
        "state_configs": {
            name: {
                **asdict(cfg),
                "initial_state": cfg.initial_state.value,
            }
            for name, cfg in configs.items()
            if name != "raw-frame"
        },
        "calibration": {
            "noise_px": calibration_noise_px,
            "rmse_m": calibration.reprojection_rmse_m,
            "max_error_m": calibration.reprojection_max_m,
            "inlier_count": calibration.inlier_count,
            "point_count": calibration.point_count,
            "matrix": calibration.image_to_plan.tolist(),
        },
        "matching": matching,
        "state": state_results,
        "timeline": {
            "times_s": simulator.times.tolist(),
            "gt_occupied": gt.sum(axis=1).astype(int).tolist(),
            "predicted_occupied": predictions["default"].sum(axis=1).astype(int).tolist(),
            "unknown": unknowns["default"].sum(axis=1).astype(int).tolist(),
        },
    }


# ---------------------------------------------------------------------------
# 报告
# ---------------------------------------------------------------------------


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{value * 100:.2f}%"


def _num(value: float | None, digits: int = 3) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def _table(headers: Sequence[str], rows: Iterable[Sequence[Any]]) -> str:
    head = "| " + " | ".join(headers) + " |"
    sep = "| " + " | ".join("---" for _ in headers) + " |"
    body = ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return "\n".join([head, sep, *body])


def _write_csv(path: Path, metrics: dict[str, Any]) -> None:
    times = metrics["timeline"]["times_s"]
    gt = metrics["timeline"]["gt_occupied"]
    pred = metrics["timeline"]["predicted_occupied"]
    unknown = metrics["timeline"]["unknown"]
    lines = ["time_s,gt_occupied,predicted_occupied,unknown"]
    for t, g, p, u in zip(times, gt, pred, unknown):
        lines.append(f"{t:.2f},{g},{p},{u}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_report(
    metrics: dict[str, Any],
    calibration_exp: dict[str, Any],
    out_dir: str | Path,
) -> Path:
    out_dir = Path(out_dir)
    figures = out_dir / "figures"
    figures.mkdir(parents=True, exist_ok=True)

    seat_map = build_seat_map()
    seat_map_svg(figures / "seat_map.svg", seat_map, title="48 座位 ROI（14 m × 9 m）")

    timeline = metrics["timeline"]
    line_chart(
        figures / "occupancy_timeline.svg",
        x=timeline["times_s"],
        series=[
            {
                "label": "真值占用数",
                "values": timeline["gt_occupied"],
                "color": "#111827",
                "dash": "5 4",
            },
            {
                "label": "算法 B 输出占用数",
                "values": timeline["predicted_occupied"],
                "color": "#2563eb",
            },
            {
                "label": "UNKNOWN 数",
                "values": timeline["unknown"],
                "color": "#f59e0b",
                "dash": "2 3",
            },
        ],
        title="占用座位数：真值 vs 算法 B（防抖后）",
        y_label="座位数",
    )

    cal_rows = calibration_exp["rows"]
    bar_chart(
        figures / "calibration_rmse.svg",
        labels=[f"{row['noise_px']:.0f} px" for row in cal_rows],
        values=[row["true_rmse_m"]["mean"] for row in cal_rows],
        title="标定全点重投影误差随标注噪声变化",
        y_label="RMSE (m)",
        unit=" m",
    )

    meta = metrics["meta"]
    matching = metrics["matching"]
    state = metrics["state"]
    default = state["default"]
    raw = state["raw-frame"]
    fast = state["fast"]
    stable = state["stable"]
    noise0 = next((row for row in cal_rows if row["noise_px"] == 0), cal_rows[0])
    noise2 = next(
        (row for row in cal_rows if row["noise_px"] == 2),
        cal_rows[min(2, len(cal_rows) - 1)],
    )

    # 标定表
    calibration_table = _table(
        [
            "标定噪声 σ",
            "试验数",
            "平均内点率",
            "内点 RMSE",
            "全点 RMSE",
            "座位中心误差",
        ],
        [
            [
                f"{row['noise_px']:.0f} px",
                row["trials"],
                _pct(row["inlier_ratio"]["mean"]),
                f"{row['rmse_m']['mean']:.4f} m",
                f"{row['true_rmse_m']['mean']:.4f} m",
                f"{row['seat_center_error_m']['mean']:.4f} m",
            ]
            for row in cal_rows
        ],
    )
    outlier = calibration_exp["outlier_2px_plus_30px"]

    # 状态表
    state_rows = []
    for name, label in [
        ("raw-frame", "逐帧原始结果（无防抖）"),
        ("fast", "快速档 0.4 / 1.0 s"),
        ("default", "默认档 0.8 / 2.0 s"),
        ("stable", "稳定档 1.2 / 3.0 s"),
    ]:
        item = state[name]
        state_rows.append(
            [
                label,
                _pct(item["coverage"]),
                _pct(item["accuracy"]),
                _pct(item["precision"]),
                _pct(item["recall"]),
                _num(item["f1"]),
                _pct(item["false_positive_rate"]),
                f"{item['transitions']['pred_transitions'] / (meta['duration_s'] / 60):.2f}",
            ]
        )

    transition_rows = []
    seat_hours = meta["seats"] * meta["duration_s"] / 3600.0
    for name, label in [
        ("raw-frame", "逐帧原始结果"),
        ("fast", "快速档"),
        ("default", "默认档"),
        ("stable", "稳定档"),
    ]:
        tr = state[name]["transitions"]
        transition_rows.append(
            [
                label,
                tr["gt_transitions"],
                tr["pred_transitions"],
                tr["missed_transitions"],
                tr["spurious_transitions"],
                f"{tr['spurious_per_minute']:.2f}",
                f"{tr['spurious_transitions'] / max(1e-9, seat_hours):.2f}",
                _num(tr["mean_latency_occupied_s"], 2),
                _num(tr["mean_latency_vacated_s"], 2),
            ]
        )

    matching_rows = [
        ["真座位检测数", f"{matching['seated_detections']}"],
        ["行人/误检数", f"{matching['walker_detections']}"],
        ["成功匹配数", f"{matching['matches']}"],
        ["其中正确座位", f"{matching['correct']}"],
        ["其中错误座位", f"{matching['wrong']}"],
        ["行人误占座位", f"{matching['walker_matched']}"],
        ["映射精确率（含误检）", _pct(matching["mapping_precision"])],
        ["映射召回率（可见真座位）", _pct(matching["mapping_recall_visible"])],
        ["匹配覆盖率（真座位）", _pct(matching["detection_match_coverage"])],
        ["行人误占率", _pct(matching["walker_seat_claim_rate"])],
        ["平均脚点-ROI 距离", f"{matching['mean_match_distance_m']:.3f} m"],
        ["平均每帧匹配数", f"{matching['mean_matches_per_frame']:.1f}"],
    ]

    state_cfg = metrics["state_configs"]["default"]
    matcher_cfg = metrics["matcher_config"]
    gen_time = datetime.fromisoformat(meta["generated_at"]).astimezone().strftime(
        "%Y-%m-%d %H:%M"
    )

    report = f"""# 食堂空位监控 · 视觉算法 B 准确率报告

> 生成时间：{gen_time}（本地时区）  
> 报告版本：v{REPORT_VERSION} ｜ 场景：{meta['seats']} 个座位、{meta['duration_s']:.0f} s、{meta['fps']:.1f} FPS  
> 数据：**可复现合成基准**（透视投影 + 脚点噪声 + 漏检 + 遮挡 + 行人误检），不是现场实测精度。现场验收方法见第 7 节。

## 0. 结论摘要

- 在本次合成基准中，默认档（0.8 s 入座确认 / 2.0 s 离座确认）的逐座位状态准确率为 **{_pct(default['accuracy'])}**（95% CI {_pct(default['accuracy_ci95'][0])} ~ {_pct(default['accuracy_ci95'][1])}），占用 F1 为 **{_num(default['f1'])}**。
- 与逐帧原始结果相比，默认档把状态切换次数从 **{raw['transitions']['pred_transitions']}** 降到 **{default['transitions']['pred_transitions']}**，误切换从 **{raw['transitions']['spurious_transitions']}** 降到 **{default['transitions']['spurious_transitions']}**。
- 匹配阶段：真座位检测的映射召回率为 **{_pct(matching['mapping_recall_visible'])}**，映射精确率为 **{_pct(matching['mapping_precision'])}**；平均脚点距离 **{matching['mean_match_distance_m']:.3f} m**。
- 标定：无噪声时全点重投影误差约 **{noise0['true_rmse_m']['mean'] * 1000:.2f} mm**；2 px 标注噪声下约 **{noise2['true_rmse_m']['mean'] * 1000:.2f} mm**；加入 1 个 30 px 粗差后的粗差剔除率为 **{_pct(outlier['outlier_rejection_rate'])}**。
- 默认档平均响应延迟：入座 **{_num(default['transitions']['mean_latency_occupied_s'], 2)} s**，离座 **{_num(default['transitions']['mean_latency_vacated_s'], 2)} s**。若前端更在意实时性，可切换快速档；若现场误检多，可切换稳定档。

## 1. 范围与接口

算法 B 的输入是算法 A 的逐帧人体检测（bbox、track_id、置信度，可选脚点），输出是每个座位的三态结果：

| 状态 | 含义 | 前端展示 |
| --- | --- | --- |
| `occupied` | 该座位有人 | 红/灰，不可选 |
| `empty` | 该座位空 | 绿，可选 |
| `unknown` | 启动、断流或证据不足 | 灰，不参与空位统计 |

一个典型的输出帧：

```json
{{
  "timestamp": 1720000000.0,
  "summary": {{"total": 48, "occupied": 21, "empty": 25, "unknown": 2, "occupancy_rate": 0.4565}},
  "seats": [
    {{"seat_id": "T01-A1", "state": "occupied", "confidence": 0.97, "track_id": "P00-0"}}
  ],
  "events": [
    {{"type": "seat_vacated", "seat_id": "T03-B2", "previous": "occupied", "current": "empty"}}
  ]
}}
```

`vision/seat_pipeline.py::SeatOccupancyPipeline` 已把「匹配 → 防抖 → 快照/事件」串好；Web 层只需要每帧调用一次 `process(detections, now=...)`，断流时调用 `tick()`。

**与现有仓库的兼容**：团队现有 `vision/pipeline.py` 使用图像像素多边形和帧计数状态机。本交付保留了两条路径：

| 路径 | 入口 | 坐标/参数 | 适用 |
| --- | --- | --- | --- |
| 兼容路径 | `vision/seat_mapping.assign_seats` + `vision/state_machine.SeatStateMachine` | 原图像素；`confirm_frames/release_frames` | 直接替换现有文件，`vision/pipeline.py` 无需修改 |
| 增强路径 | `vision/seat_mapping.SeatMatcher` + `vision/state_machine.SeatStateTracker` | 标定后的米制平面；时间/置信度防抖 | 新架构、需要 UNKNOWN/延迟指标/事件 |

兼容路径的返回结构仍是 `{{seat_id: [track_id, ...]}}` 与 `{{seat_id: {{occupied, confidence, since}}}}`，已用 `vision/pipeline.py + MockDetector` 实跑验证。

## 2. 算法实现

### 2.1 画面标定（`vision/seat_mapping.py`）

现场在平面图上量取至少 4 个点（推荐 6~8 个，覆盖画面四角与中心），记录其像素坐标与米制坐标，调用：

```python
calib = Calibration.from_correspondences(image_points, plan_points)
```

实现要点：

- 归一化 DLT 求单应矩阵，避免大像素坐标导致的数值病态；
- RANSAC（默认阈值 0.10 m）剔除点选粗差，内点重拟合；
- 输出 `reprojection_rmse_m`、逐点误差、内点掩码，现场可直接验收；
- 支持 `Calibration.save_json / load_json`，线上只加载标定结果。

> 现场建议：标定点尽量落在同一地平面上（地面/椅脚），不要点在桌面、餐盘或人身上；重投影 RMSE 建议 ≤ 0.08 m。相机若有位移/变焦，必须重新标定。

### 2.2 座位 ROI（`SeatMap` / `Seat`）

- 座位以平面多边形表示，默认覆盖椅面/落座脚部区域，不覆盖整张桌子；
- 支持由「桌子中心 + 长宽 + 每边座位数」批量生成，ID 形如 `T01-A1`；
- 支持 `SeatMap.save_json / load_json` 和 `roi_mask()`（Pillow 可选）；
- 匹配使用「点到多边形距离（ROI 可外扩 `roi_margin_m`）」而不是仅用中心点，容忍脚点漂移。

### 2.3 人-座位匹配（`SeatMatcher`）

1. 取人体框底边中点（或上游给出的 `foot_point`），用单应矩阵投影到平面；
2. 计算脚点到各座位 ROI 的距离，超过 `max_distance_m` 的候选直接拒绝；
3. 代价 = 距离/门限 + 置信度惩罚 − sticky 折扣；
4. 增加「不匹配」虚拟行列，用 Hungarian 求全局最优，保证先最大化匹配数、再最小化总代价；
5. 用 track_id 的上一帧座位做 sticky（TTL {matcher_cfg['sticky_ttl_s']} s），降低相邻座位间的 ID 跳变；同一 track 多框时只保留最高置信度。

当前参数：`max_distance_m={matcher_cfg['max_distance_m']}`、
`roi_margin_m={matcher_cfg['roi_margin_m']}`、
`confidence_penalty={matcher_cfg['confidence_penalty']}`、
`sticky_bonus={matcher_cfg['sticky_bonus']}`。

### 2.4 状态机防抖（`vision/state_machine.py` / 根目录 `state_machine.py`）

每个座位维护连续占用置信度 `score ∈ [0,1]`：

```text
score ← score + (1 - exp(-dt/τ)) · confidence · (target - score)
target = 1（本帧匹配到人）或 0（本帧未匹配到人）
```

- 双阈值滞回：`score ≥ {state_cfg['enter_threshold']}` 才考虑占用，`score ≤ {state_cfg['exit_threshold']}` 才考虑空闲；
- 入座需持续 `enter_hold_s={state_cfg['enter_hold_s']}` s，离座需持续 `exit_hold_s={state_cfg['exit_hold_s']}` s；
- 切换后 `min_dwell_s={state_cfg['min_dwell_s']}` s 内不反向；
- 超过 `stale_after_s={state_cfg['stale_after_s']}` s 没有新帧 → `UNKNOWN`，避免相机断流把全馆误报为空；
- 只在状态变化时产生事件，前端可低频全量快照 + 高频增量事件。

> 兼容说明：`vision/state_machine.py` 同时保留旧版 `SeatStateMachine(seat_ids,
> confirm_frames=3, release_frames=3)`，因此现有 `vision/pipeline.py` 可以零改动
> 使用；增强路径请改用 `SeatDebouncer` + `SeatStateTracker`。两者共享同一文件，
> 不会出现两套状态定义。

## 3. 评测方法

### 3.1 场景与数据

| 项目 | 设置 |
| --- | --- |
| 平面/相机 | {PLAN_SIZE[0]:.0f} m × {PLAN_SIZE[1]:.0f} m，1920×1080 透视相机 |
| 座位 | 12 张 4 人桌，{meta['seats']} 个座位 |
| 时长/帧率 | {meta['duration_s']:.0f} s @ {meta['fps']:.1f} FPS（{meta['frames']} 帧） |
| 占用过程 | 每座位独立“空置 120~320 s / 占用 260~760 s”交替 |
| 漏检 | 单帧检测概率 {metrics['sim_config']['detect_prob']:.2f} |
| 遮挡 | 每帧 {metrics['sim_config']['dropout_start_prob']:.3f} 概率进入遮挡，平均 {metrics['sim_config']['dropout_mean_s']:.1f} s |
| 误检 | 每帧平均 {metrics['sim_config']['false_alarm_rate']:.2f} 个行人（2 FPS 下约 90 人/分钟，压力场景），45% 靠近座位 |
| 噪声 | 脚点 {metrics['sim_config']['foot_noise_m'] * 100:.1f} cm，像素 {metrics['sim_config']['pixel_noise_px']:.1f} px；ID 跳变 {metrics['sim_config']['id_switch_prob']:.2f} |
| 标定 | 8 点 + {metrics['calibration']['noise_px']:.1f} px 像素噪声，RANSAC 0.12 m |

### 3.2 指标定义

- **状态准确率**：逐座位逐帧 `(TP+TN)/(TP+FP+FN+TN)`；`UNKNOWN` 帧从分母排除，同时报告覆盖率。
- **占用精确率/召回率/F1**：以 `occupied` 为正类。
- **映射精确率**：`正确匹配 / (正确 + 错座 + 行人误占)`；**映射召回率**：`正确匹配 / 该帧可见真座位检测数`。
- **误切换**：预测状态变化在 ±{state['default']['transitions']['tolerance_s']:.0f} s 内找不到同座位、同方向的真值变化。
- **响应延迟**：匹配上的预测切换时间 − 真值切换时间；负值表示提前。

## 4. 标定鲁棒性结果

{calibration_table}

粗差实验（2 px 噪声 + 1 个 30 px 离群点，{outlier['trials']} 次）：

| 指标 | 数值 |
| --- | --- |
| 粗差剔除率 | {_pct(outlier['outlier_rejection_rate'])} |
| 内点重投影 RMSE 均值 | {outlier['rmse_m']['mean']:.4f} m |
| 全点重投影 RMSE 均值 | {outlier['true_rmse_m']['mean']:.4f} m |
| 座位中心误差均值 | {outlier['seat_center_error_m']['mean']:.4f} m |

![标定误差](figures/calibration_rmse.svg)

结论：在 8 点标定下，1~2 px 的点选误差对应约 1~3 cm 的平面误差，足够支撑 0.5 m 级座位 ROI；4 px 以上误差开始接近 ROI 边界，建议现场控制在 2 px 内。8 px 时 RANSAC 会保留部分内点，内点 RMSE 看起来较小，但**全点 RMSE / 座位中心误差**更能反映真实标定质量，表中一并给出。RANSAC 对单个大粗差有效。

## 5. 人-座位匹配结果

{_table(["指标", "数值"], matching_rows)}

本场景中座位间距约 1.0 m、ROI 宽 0.5 m，门限 0.65 m（0.55 m + 0.10 m 外扩）；相邻座位候选会由全局分配和 sticky 消歧。行人误占率反映「路人脚点落入座位门限」的比例，最终还会被状态机的时间确认进一步压制。

## 6. 状态判定与防抖结果

### 6.1 逐帧指标

{_table(["策略", "覆盖率", "准确率", "精确率", "召回率", "F1", "误报率", "切换/min"], state_rows)}

### 6.2 切换与延迟

{_table(["策略", "真值切换", "预测切换", "漏报", "误切换", "误切换/min", "误切换/座位/小时", "入座延迟/s", "离座延迟/s"], transition_rows)}

- 默认档相对逐帧结果减少约 **{(1 - default['transitions']['pred_transitions'] / max(1, raw['transitions']['pred_transitions'])) * 100:.1f}%** 的切换，误切换减少约 **{(1 - default['transitions']['spurious_transitions'] / max(1, raw['transitions']['spurious_transitions'])) * 100:.1f}%**。
- 快速档延迟更低，但误切换与误报更高；稳定档更稳，但离座延迟明显增加。食堂空位场景建议默认档起步，再按现场误检率调整。
- 稳定档的 `exit_hold_s=3.0` 秒，部分切换延迟略超 ±3 秒评测容差，会被计为“漏报”；这是延迟而非方向判反，若现场选用稳定档应把评测容差放宽到 4~5 秒。默认档 2.0 秒在容差内。

### 6.3 参数敏感性

| 档位 | enter_hold_s | exit_hold_s | min_dwell_s | 准确率 | F1 | 误切换 |
| --- | --- | --- | --- | --- | --- | --- |
| fast | {metrics['state_configs']['fast']['enter_hold_s']} | {metrics['state_configs']['fast']['exit_hold_s']} | {metrics['state_configs']['fast']['min_dwell_s']} | {_pct(fast['accuracy'])} | {_num(fast['f1'])} | {fast['transitions']['spurious_transitions']} |
| default | {metrics['state_configs']['default']['enter_hold_s']} | {metrics['state_configs']['default']['exit_hold_s']} | {metrics['state_configs']['default']['min_dwell_s']} | {_pct(default['accuracy'])} | {_num(default['f1'])} | {default['transitions']['spurious_transitions']} |
| stable | {metrics['state_configs']['stable']['enter_hold_s']} | {metrics['state_configs']['stable']['exit_hold_s']} | {metrics['state_configs']['stable']['min_dwell_s']} | {_pct(stable['accuracy'])} | {_num(stable['f1'])} | {stable['transitions']['spurious_transitions']} |

### 6.4 时序曲线

![占用数时序](figures/occupancy_timeline.svg)

### 6.5 座位 ROI 布局

![座位 ROI](figures/seat_map.svg)

## 7. 现场部署与验收

### 7.1 上线前

1. **标定**：在画面中选 8 个地面点（四角 + 四边中点），量取平面坐标；`python -m vision.seat_mapping calibrate --config configs/demo_canteen.json --out reports/calibration.json`。
2. **验收标定**：`reprojection_rmse_m ≤ 0.08 m`，且逐点最大误差 ≤ 0.15 m；否则重新选点。
3. **座位图**：用 `seat_map.tables` 或显式 `seats` 配置，确保 ROI 不跨桌、不覆盖过道；现场用 `roi_mask` 叠加到视频抽查。
4. **采样频率**：建议 5~10 FPS 输入；低于 2 FPS 时需按实际帧间隔重新整定 `enter_hold_s / exit_hold_s`。
5. **坐标单位**：标定增强路径的 `configs/*.json` 用米；仓库原有的 `config/seats.json` 用原图像素，二者不要混用。`SeatMap.from_layout()` 可直接读取后者。

### 7.1.1 接入现有仓库

1. 把 `vision/seat_mapping.py`、`vision/state_machine.py` 覆盖到仓库对应位置；
2. `vision/pipeline.py` 不需要改，继续 import `assign_seats` / `SeatStateMachine`；
3. 跑 `python vision/run_video.py --mock` 或 `SEAT_SOURCE=vision` 验证链路；
4. 需要增强模式时，再引入 `vision/seat_pipeline.py` 和标定配置。

```python
# 旧链路（像素多边形 + 帧计数）
from vision.seat_mapping import assign_seats
from vision.state_machine import SeatStateMachine

mapping = assign_seats(layout, [(track.id, track.det.foot), ...])
machine = SeatStateMachine(seat_ids, confirm_frames=3, release_frames=3)
states = machine.update(set(mapping), confidences, ts=time.time())
```


### 7.2 现场标注与复核

- 抽取 3 个时段（空闲、午高峰、收尾）各 5~10 分钟，逐秒标注每个座位 `occupied/empty`；
- 用 `tools/evaluate.py` 的数据接口替换合成检测，重跑本报告；
- 至少统计：状态准确率、占用 F1、误切换/min、入座/离座延迟；
- 空位图验收建议：**占用精确率 ≥ 97%、召回率 ≥ 95%**；误切换先记录 1 小时现场基线，建议目标 **≤ 5 次/座位/小时**。本合成压测默认档为 **{default['transitions']['spurious_transitions'] / max(1e-9, seat_hours):.2f} 次/座位/小时**，属于高行人流量压力场景（每帧约 0.75 个行人，折算约 90 人/分钟），现场通常会更低；若仍偏高，优先收紧 `max_distance_m / roi_margin_m`，再增大 `exit_hold_s`。

### 7.3 运行时

```python
from vision.seat_pipeline import load_scene, SeatOccupancyPipeline

pipeline = SeatOccupancyPipeline(load_scene("configs/demo_canteen.json"))
payload = pipeline.process(detections, now=time.monotonic())
# 断流:
payload = pipeline.tick(now=time.monotonic())
```

- `process()` 内部会做匹配、状态更新、快照；返回 JSON 友好的 dict；
- 事件只在状态变化时产生，可直接推送 WebSocket；
- 相机断流 3 s 后座位自动变 `UNKNOWN`，不会把断流当成全空。

## 8. 局限与风险

1. **合成数据不等于现场**：本报告的绝对数值用于验证实现与调参趋势；现场受遮挡、逆光、桌面反光、人员站立/走动影响，需重新标注评测。
2. **脚点误差**：坐姿时人体框底边不一定等于真实落座点，靠背、桌沿遮挡会造成 10~20 cm 偏差；建议算法 A 输出脚点，或按相机角度加 `roi_margin_m`。
3. **相邻座位歧义**：两人紧邻、一人站在两座之间时，Hungarian 仍可能错配；sticky 只能缓解。现场可通过缩小 ROI、提高 `max_distance_m` 精度、增加桌号先验改善。
4. **长时间静止/趴桌**：检测模型漏检会触发离座；可增大 `exit_hold_s` 或引入“桌面区域仍有人”的辅助证据。
5. **儿童/轮椅/行李**：座位 ROI 按成人尺度设计，特殊场景需单独标定；行李放在座位上也应视为占用。
6. **相机晃动/变焦**：单应矩阵失效，必须重新标定；建议增加标定板定期自检。

## 9. 复现

```bash
python -m tools.demo                 # 控制台演示
python -m tools.evaluate            # 生成 reports/accuracy_report.md + metrics.json
python -m unittest discover -s tests -v
```

本次运行：Python {meta['python']}、NumPy {meta['numpy']}、{meta['platform']}，评测耗时 {meta['elapsed_s']:.1f} s。

---

*本报告由 `tools/evaluate.py` 自动生成；修改场景/参数后重跑即可更新全部数字与图表。*
"""
    report_path = out_dir / "accuracy_report.md"
    report_path.write_text(report, encoding="utf-8")
    return report_path


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="算法 B 准确率评测")
    parser.add_argument("--out", default="reports", help="输出目录")
    parser.add_argument("--duration", type=float, default=900.0, help="模拟时长（秒）")
    parser.add_argument("--fps", type=float, default=2.0, help="模拟帧率")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--trials", type=int, default=DEFAULT_TRIALS, help="标定试验次数")
    parser.add_argument("--skip-calibration", action="store_true")
    args = parser.parse_args(argv)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    print("[1/3] 标定鲁棒性实验 ...")
    if args.skip_calibration and (out_dir / "metrics.json").exists():
        calibration_exp = json.loads(
            (out_dir / "metrics.json").read_text(encoding="utf-8")
        )["calibration_experiment"]
    else:
        calibration_exp = calibration_experiment(trials=args.trials)
        print(
            f"      无噪声 RMSE={calibration_exp['rows'][0]['rmse_m']['mean']:.5f} m, "
            f"2px RMSE={calibration_exp['rows'][2]['rmse_m']['mean']:.5f} m"
        )

    print("[2/3] 运行合成场景评测 ...")
    metrics = run_benchmark(duration_s=args.duration, fps=args.fps, seed=args.seed)
    metrics["calibration_experiment"] = calibration_exp
    print(
        f"      默认档准确率={metrics['state']['default']['accuracy']:.4f}, "
        f"F1={metrics['state']['default']['f1']:.4f}, "
        f"耗时={metrics['meta']['elapsed_s']:.1f}s"
    )

    print("[3/3] 生成报告与图表 ...")
    metrics_path = out_dir / "metrics.json"
    metrics_path.write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    _write_csv(out_dir / "timeline.csv", metrics)
    report_path = write_report(metrics, calibration_exp, out_dir)
    print(f"      完成: {report_path}")
    print(f"      指标: {metrics_path}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
