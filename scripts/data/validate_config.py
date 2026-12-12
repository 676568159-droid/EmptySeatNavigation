#!/usr/bin/env python3
"""校验 config/seats.json：ID 唯一、多边形合法、中心点合理。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from vision.seat_mapping import point_in_polygon  # noqa: E402


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate(layout: dict) -> list[str]:
    errors: list[str] = []
    image = layout.get("image") or {}
    width = image.get("width")
    height = image.get("height")
    if not _is_number(width) or width <= 0:
        errors.append("image.width 必须是正数")
    if not _is_number(height) or height <= 0:
        errors.append("image.height 必须是正数")

    seats = layout.get("seats")
    if not isinstance(seats, list) or not seats:
        errors.append("seats 必须是非空数组")
        return errors

    seen: set[str] = set()
    for index, seat in enumerate(seats):
        prefix = f"seats[{index}]"
        if not isinstance(seat, dict):
            errors.append(f"{prefix} 不是对象")
            continue
        seat_id = seat.get("id")
        if not isinstance(seat_id, str) or not seat_id.strip():
            errors.append(f"{prefix}.id 必须是非空字符串")
            continue
        if seat_id in seen:
            errors.append(f"座位 ID 重复: {seat_id}")
        seen.add(seat_id)

        polygon = seat.get("polygon")
        if not isinstance(polygon, list) or len(polygon) < 3:
            errors.append(f"{seat_id}.polygon 至少需要 3 个点")
            continue
        bad_point = False
        for point in polygon:
            if (
                not isinstance(point, list)
                or len(point) != 2
                or not all(_is_number(v) for v in point)
            ):
                errors.append(f"{seat_id}.polygon 含非法坐标: {point!r}")
                bad_point = True
                break
        if bad_point:
            continue

        center = seat.get("center")
        if center is not None:
            if (
                not isinstance(center, list)
                or len(center) != 2
                or not all(_is_number(v) for v in center)
            ):
                errors.append(f"{seat_id}.center 必须是 [x, y]")
            elif not point_in_polygon((center[0], center[1]), polygon):
                errors.append(f"{seat_id}.center 不在自己的 polygon 内")

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="校验座位布局配置")
    parser.add_argument("--config", default=str(ROOT / "config" / "seats.json"))
    args = parser.parse_args()

    path = Path(args.config)
    try:
        layout = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        print(f"FAIL  文件不存在: {path}")
        return 1
    except json.JSONDecodeError as exc:
        print(f"FAIL  JSON 解析失败: {exc}")
        return 1

    errors = validate(layout)
    if errors:
        print(f"FAIL  {path} 有 {len(errors)} 个问题:")
        for error in errors:
            print("  -", error)
        return 1

    print(f"PASS  {path} 校验通过，共 {len(layout['seats'])} 个座位。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
