#!/usr/bin/env python3
"""校验 data/state.json 是否符合后端契约。"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _is_count(value: object) -> bool:
    """计数必须是整数；bool 是 int 的子类，要单独排除。"""
    return isinstance(value, int) and not isinstance(value, bool)


def validate(state: dict) -> list[str]:
    errors: list[str] = []
    seats = state.get("seats")
    if not isinstance(seats, list) or not seats:
        errors.append("seats 必须是非空数组")
        return errors

    ids: set[str] = set()
    occupied = 0
    for index, seat in enumerate(seats):
        prefix = f"seats[{index}]"
        if not isinstance(seat, dict):
            errors.append(f"{prefix} 不是对象")
            continue
        seat_id = seat.get("id")
        if not isinstance(seat_id, str) or not seat_id:
            errors.append(f"{prefix}.id 必须是非空字符串")
        elif seat_id in ids:
            errors.append(f"座位 ID 重复: {seat_id}")
        else:
            ids.add(seat_id)
        if not isinstance(seat.get("occupied"), bool):
            errors.append(f"{prefix}.occupied 必须是布尔值")
        elif seat["occupied"]:
            occupied += 1
        confidence = seat.get("confidence", 0.0)
        if not isinstance(confidence, (int, float)) or isinstance(confidence, bool):
            errors.append(f"{prefix}.confidence 必须是数字")
        elif not 0.0 <= float(confidence) <= 1.0:
            errors.append(f"{prefix}.confidence 必须在 [0, 1]")

    stats = state.get("stats")
    if stats is not None:
        if not isinstance(stats, dict):
            errors.append("stats 必须是对象")
        else:
            total = stats.get("total")
            free = stats.get("free")
            occupied_stat = stats.get("occupied")
            for name, value in (
                ("total", total),
                ("free", free),
                ("occupied", occupied_stat),
            ):
                if not _is_count(value):
                    errors.append(f"stats.{name}={value!r} 必须是整数")
            if _is_count(total) and total != len(seats):
                errors.append(f"stats.total={total} 与 seats 数量 {len(seats)} 不一致")
            if _is_count(occupied_stat) and occupied_stat != occupied:
                errors.append(
                    f"stats.occupied={occupied_stat} 与实际占用 {occupied} 不一致"
                )
            if (
                all(_is_count(v) for v in (free, total, occupied_stat))
                and free + occupied_stat != total
            ):
                errors.append("stats.free + stats.occupied != stats.total")
            rate = stats.get("occupancyRate")
            if isinstance(rate, (int, float)) and not isinstance(rate, bool) and total:
                expected = occupied / total
                if not math.isclose(float(rate), expected, rel_tol=1e-3, abs_tol=1e-3):
                    errors.append(
                        f"stats.occupancyRate={rate} 与 {expected:.4f} 不一致"
                    )

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="校验 state.json")
    parser.add_argument("--state", default=str(ROOT / "data" / "state.json"))
    args = parser.parse_args()

    path = Path(args.state)
    try:
        state = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        print(f"FAIL  文件不存在: {path}")
        return 1
    except json.JSONDecodeError as exc:
        print(f"FAIL  JSON 解析失败: {exc}")
        return 1

    errors = validate(state)
    if errors:
        print(f"FAIL  {path} 有 {len(errors)} 个问题:")
        for error in errors:
            print("  -", error)
        return 1

    print(f"PASS  {path} 校验通过，共 {len(state['seats'])} 个座位。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
