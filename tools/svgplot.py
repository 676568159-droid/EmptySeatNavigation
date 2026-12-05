"""极简 SVG 图表生成（不依赖 matplotlib）。"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Sequence
from xml.sax.saxutils import escape

from vision.seat_mapping import SeatMap


def _svg_document(width: int, height: int, body: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="Segoe UI, Microsoft YaHei, '
        f'Arial, sans-serif">\n'
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>\n'
        f"{body}\n</svg>\n"
    )


def _downsample(values: Sequence[float], limit: int = 480) -> list[float]:
    if len(values) <= limit:
        return list(values)
    step = max(1, math.ceil(len(values) / limit))
    sampled = list(values[::step])
    if sampled[-1] != values[-1]:
        sampled.append(values[-1])
    return sampled


def line_chart(
    path: str | Path,
    *,
    x: Sequence[float],
    series: Sequence[dict[str, Any]],
    title: str,
    y_label: str,
    x_label: str = "时间 (s)",
    width: int = 960,
    height: int = 360,
) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    left, right, top, bottom = 78, 30, 52, 58
    plot_w = width - left - right
    plot_h = height - top - bottom
    x_min, x_max = float(min(x)), float(max(x))
    if x_max <= x_min:
        x_max = x_min + 1.0

    all_values = [float(v) for item in series for v in item["values"]]
    y_max = max(1.0, max(all_values) if all_values else 1.0)
    y_max = math.ceil(y_max * 1.15)
    if y_max <= 5:
        y_max = 5

    def px(value: float) -> float:
        return left + (value - x_min) / (x_max - x_min) * plot_w

    def py(value: float) -> float:
        return top + plot_h - value / y_max * plot_h

    parts: list[str] = []
    parts.append(
        f'<text x="{width / 2:.0f}" y="30" text-anchor="middle" font-size="18" '
        f'font-weight="600" fill="#111827">{escape(title)}</text>'
    )
    # 网格与刻度
    for i in range(6):
        value = y_max * i / 5
        y = py(value)
        parts.append(
            f'<line x1="{left}" y1="{y:.1f}" x2="{left + plot_w}" y2="{y:.1f}" '
            f'stroke="#e5e7eb" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{left - 10}" y="{y + 4:.1f}" text-anchor="end" '
            f'font-size="11" fill="#6b7280">{value:.0f}</text>'
        )
    for i in range(6):
        tick_value = x_min + (x_max - x_min) * i / 5
        tick_x = px(tick_value)
        parts.append(
            f'<line x1="{tick_x:.1f}" y1="{top}" x2="{tick_x:.1f}" y2="{top + plot_h}" '
            f'stroke="#f3f4f6" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{tick_x:.1f}" y="{top + plot_h + 22}" text-anchor="middle" '
            f'font-size="11" fill="#6b7280">{tick_value:.0f}</text>'
        )
    parts.append(
        f'<line x1="{left}" y1="{top + plot_h}" x2="{left + plot_w}" '
        f'y2="{top + plot_h}" stroke="#9ca3af" stroke-width="1.2"/>'
    )
    parts.append(
        f'<line x1="{left}" y1="{top}" x2="{left}" y2="{top + plot_h}" '
        f'stroke="#9ca3af" stroke-width="1.2"/>'
    )
    parts.append(
        f'<text x="18" y="{top + plot_h / 2:.0f}" transform="rotate(-90 18 '
        f'{top + plot_h / 2:.0f})" text-anchor="middle" font-size="12" '
        f'fill="#374151">{escape(y_label)}</text>'
    )
    parts.append(
        f'<text x="{left + plot_w / 2:.0f}" y="{height - 12}" text-anchor="middle" '
        f'font-size="12" fill="#374151">{escape(x_label)}</text>'
    )

    for idx, item in enumerate(series):
        color = item.get("color", "#2563eb")
        values = _downsample([float(v) for v in item["values"]])
        xs = _downsample([float(v) for v in x])
        if len(xs) != len(values):
            n = min(len(xs), len(values))
            xs, values = xs[:n], values[:n]
        points = " ".join(f"{px(xv):.1f},{py(yv):.1f}" for xv, yv in zip(xs, values))
        dash = item.get("dash")
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        parts.append(
            f'<polyline points="{points}" fill="none" stroke="{color}" '
            f'stroke-width="2.1" stroke-linejoin="round" stroke-linecap="round"{dash_attr}/>'
        )
        lx = left + 8
        ly = top + 16 + idx * 18
        parts.append(
            f'<line x1="{lx}" y1="{ly}" x2="{lx + 22}" y2="{ly}" stroke="{color}" '
            f'stroke-width="2.4"{dash_attr}/>'
        )
        parts.append(
            f'<text x="{lx + 28}" y="{ly + 4}" font-size="12" fill="#374151">'
            f"{escape(str(item['label']))}</text>"
        )

    path.write_text(_svg_document(width, height, "\n".join(parts)), encoding="utf-8")
    return path


def bar_chart(
    path: str | Path,
    *,
    labels: Sequence[str],
    values: Sequence[float],
    title: str,
    y_label: str,
    unit: str = "",
    width: int = 760,
    height: int = 340,
    color: str = "#2563eb",
) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    left, right, top, bottom = 78, 30, 52, 72
    plot_w = width - left - right
    plot_h = height - top - bottom
    y_max = max(values) if values else 1.0
    y_max = max(1e-9, y_max * 1.25)

    parts: list[str] = []
    parts.append(
        f'<text x="{width / 2:.0f}" y="30" text-anchor="middle" font-size="18" '
        f'font-weight="600" fill="#111827">{escape(title)}</text>'
    )
    for i in range(6):
        value = y_max * i / 5
        y = top + plot_h - value / y_max * plot_h
        parts.append(
            f'<line x1="{left}" y1="{y:.1f}" x2="{left + plot_w}" y2="{y:.1f}" '
            f'stroke="#e5e7eb"/>'
        )
        parts.append(
            f'<text x="{left - 10}" y="{y + 4:.1f}" text-anchor="end" '
            f'font-size="11" fill="#6b7280">{value:.2f}</text>'
        )
    parts.append(
        f'<line x1="{left}" y1="{top + plot_h}" x2="{left + plot_w}" '
        f'y2="{top + plot_h}" stroke="#9ca3af"/>'
    )
    parts.append(
        f'<text x="18" y="{top + plot_h / 2:.0f}" transform="rotate(-90 18 '
        f'{top + plot_h / 2:.0f})" text-anchor="middle" font-size="12" '
        f'fill="#374151">{escape(y_label)}</text>'
    )

    n = max(1, len(values))
    slot = plot_w / n
    bar_w = min(90.0, slot * 0.58)
    for i, (label, value) in enumerate(zip(labels, values)):
        x = left + slot * (i + 0.5) - bar_w / 2
        h = max(0.0, value / y_max * plot_h)
        y = top + plot_h - h
        parts.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{h:.1f}" '
            f'rx="4" fill="{color}" opacity="0.88"/>'
        )
        parts.append(
            f'<text x="{x + bar_w / 2:.1f}" y="{y - 7:.1f}" text-anchor="middle" '
            f'font-size="11" fill="#111827">{value:.3f}{escape(unit)}</text>'
        )
        parts.append(
            f'<text x="{left + slot * (i + 0.5):.1f}" y="{top + plot_h + 22}" '
            f'text-anchor="middle" font-size="11" fill="#374151">{escape(label)}</text>'
        )
    path.write_text(_svg_document(width, height, "\n".join(parts)), encoding="utf-8")
    return path


def seat_map_svg(
    path: str | Path,
    seat_map: SeatMap,
    *,
    title: str = "座位 ROI 布局",
    width: int = 820,
    height: int = 560,
) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    assert seat_map.plan_size is not None
    plan_w, plan_h = seat_map.plan_size
    margin_x, margin_y = 50, 58
    scale = min((width - 2 * margin_x) / plan_w, (height - 2 * margin_y) / plan_h)
    offset_x = (width - plan_w * scale) / 2
    offset_y = (height - plan_h * scale) / 2 + 8
    colors = ["#dbeafe", "#dcfce7", "#fef3c7", "#fce7f3", "#e0e7ff", "#ccfbf1"]

    def sx(x: float) -> float:
        return offset_x + x * scale

    def sy(y: float) -> float:
        return offset_y + y * scale

    parts: list[str] = []
    parts.append(
        f'<text x="{width / 2:.0f}" y="30" text-anchor="middle" font-size="18" '
        f'font-weight="600" fill="#111827">{escape(title)}</text>'
    )
    parts.append(
        f'<rect x="{sx(0):.1f}" y="{sy(0):.1f}" width="{plan_w * scale:.1f}" '
        f'height="{plan_h * scale:.1f}" fill="#fafafa" stroke="#374151" '
        f'stroke-width="1.5"/>'
    )
    for idx, seat in enumerate(seat_map):
        color = colors[idx % len(colors)]
        points = " ".join(f"{sx(float(x)):.1f},{sy(float(y)):.1f}" for x, y in seat.polygon)
        parts.append(
            f'<polygon points="{points}" fill="{color}" stroke="#6b7280" '
            f'stroke-width="0.8"/>'
        )
        cx, cy = seat.center
        parts.append(
            f'<text x="{sx(float(cx)):.1f}" y="{sy(float(cy)) + 3:.1f}" '
            f'text-anchor="middle" font-size="7.5" fill="#374151">'
            f"{escape(seat.seat_id)}</text>"
        )
    # 坐标标注
    for value in (0, plan_w / 2, plan_w):
        parts.append(
            f'<text x="{sx(value):.1f}" y="{sy(plan_h) + 18:.1f}" '
            f'text-anchor="middle" font-size="10" fill="#6b7280">{value:.1f} m</text>'
        )
    for value in (0, plan_h / 2, plan_h):
        parts.append(
            f'<text x="{sx(0) - 8:.1f}" y="{sy(value) + 3:.1f}" text-anchor="end" '
            f'font-size="10" fill="#6b7280">{value:.1f}</text>'
        )
    path.write_text(_svg_document(width, height, "\n".join(parts)), encoding="utf-8")
    return path
