"""控制台演示：不需要摄像头、不需要 OpenCV。

    python -m tools.demo --seconds 60

它会加载 ``configs/demo_canteen.json``（不存在则自动生成），用合成检测跑
完整的「匹配 → 状态机 → 事件」链路，并打印一张 ASCII 空位图。
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

from tools.simulator import build_simulator, write_demo_config
from vision.seat_pipeline import SeatOccupancyPipeline, load_scene

DEFAULT_CONFIG = Path("configs/demo_canteen.json")


def _glyph(state: str) -> str:
    return {"occupied": "O", "empty": ".", "unknown": "?"}.get(state, "?")


def _print_map(payload: dict[str, Any]) -> None:
    by_table: dict[str, list[dict[str, Any]]] = {}
    for seat in payload["seats"]:
        by_table.setdefault(str(seat["seat_id"]).split("-")[0], []).append(seat)
    for table_id in sorted(by_table):
        seats = sorted(by_table[table_id], key=lambda item: item["seat_id"])
        cells = " ".join(
            f"{seat['seat_id'].split('-')[-1]}:{_glyph(seat['state'])}" for seat in seats
        )
        print(f"  {table_id:>4}  {cells}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="算法 B 控制台演示")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--seconds", type=float, default=60.0)
    parser.add_argument("--fps", type=float, default=2.0)
    parser.add_argument("--seed", type=int, default=3)
    parser.add_argument("--out", default="reports/demo_payload.json")
    args = parser.parse_args(argv)

    config_path = Path(args.config)
    if not config_path.exists():
        write_demo_config(config_path)
        print(f"未找到配置，已生成: {config_path}")

    pipeline = SeatOccupancyPipeline(load_scene(config_path))
    simulator = build_simulator(
        seed=args.seed, duration_s=args.seconds, fps=args.fps
    )
    counter: Counter[str] = Counter()
    last_payload: dict[str, Any] | None = None
    event_samples: list[dict[str, Any]] = []

    for frame in simulator:
        payload = pipeline.process(frame.detections, now=frame.now)
        last_payload = payload
        for event in payload["events"]:
            counter[event["type"]] += 1
            if len(event_samples) < 8:
                event_samples.append(event)

    assert last_payload is not None
    summary = last_payload["summary"]
    print(
        f"\n场景: {summary['total']} 座 | 占用 {summary['occupied']} | "
        f"空位 {summary['empty']} | UNKNOWN {summary['unknown']} | "
        f"占用率 {summary['occupancy_rate']:.1%}"
    )
    print(f"匹配: {last_payload['matching']}")
    print("\n座位状态（O=占用, .=空位, ?=未知）:")
    _print_map(last_payload)

    print(f"\n事件统计: {dict(counter)}")
    for event in event_samples:
        print(
            "  "
            f"{event['at']:.1f}s {event['seat_id']} "
            f"{event['previous']} -> {event['current']} "
            f"({event['type']})"
        )

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(last_payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\n最后一帧 JSON 已写入: {out}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
