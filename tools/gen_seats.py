"""生成座位布局配置（透视梯形网格）。

默认生成 6 排 x 8 列 = 48 个座位，模拟从食堂正面看过去的透视效果。
拿到真实摄像头后，建议用 tools/seat_annotator.html 手工标注替换。

用法：
    python tools/gen_seats.py --rows 6 --cols 8 --out config/seats.json
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def build(
    rows: int = 6,
    cols: int = 8,
    width: int = 1920,
    height: int = 1080,
    top_y: float = 235.0,
    bottom_y: float = 1015.0,
    top_x: tuple[float, float] = (545.0, 1375.0),
    bottom_x: tuple[float, float] = (95.0, 1825.0),
    camera_id: str = "canteen-01",
) -> dict:
    # (rows+1) x (cols+1) 个角点，行列方向都做线性插值
    grid: list[list[list[float]]] = []
    for r in range(rows + 1):
        t = r / rows
        y = lerp(top_y, bottom_y, t)
        left = lerp(top_x[0], bottom_x[0], t)
        right = lerp(top_x[1], bottom_x[1], t)
        row = []
        for c in range(cols + 1):
            u = c / cols
            row.append([round(lerp(left, right, u), 1), round(y, 1)])
        grid.append(row)

    seats = []
    for r in range(rows):
        zone = chr(ord("A") + r) if r < 26 else "Z" + str(r)
        for c in range(cols):
            poly = [grid[r][c], grid[r][c + 1], grid[r + 1][c + 1], grid[r + 1][c]]
            cx = sum(p[0] for p in poly) / 4.0
            cy = sum(p[1] for p in poly) / 4.0
            seat_id = zone + str(c + 1)
            seats.append(
                {
                    "id": seat_id,
                    "label": seat_id,
                    "zone": zone,
                    "polygon": poly,
                    "center": [round(cx, 1), round(cy, 1)],
                }
            )

    return {
        "cameraId": camera_id,
        "image": {"width": width, "height": height},
        "seats": seats,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate trapezoid seat layout")
    parser.add_argument("--rows", type=int, default=6)
    parser.add_argument("--cols", type=int, default=8)
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--out", default="config/seats.json")
    parser.add_argument("--camera-id", default="canteen-01")
    args = parser.parse_args()

    layout = build(args.rows, args.cols, args.width, args.height, camera_id=args.camera_id)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(layout, ensure_ascii=False, indent=2), encoding="utf-8")
    print("wrote", out, "seats:", len(layout["seats"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
