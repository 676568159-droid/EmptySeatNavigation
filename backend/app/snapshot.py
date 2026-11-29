"""把各数据源的原始座位状态统一成前端契约格式。"""

from __future__ import annotations

import time


def build_snapshot(
    layout: dict,
    raw_seats: dict,
    ts: float | None = None,
    source: str = "mock",
) -> dict:
    """组装快照。

    raw_seats: {seat_id: {"occupied": bool, "confidence": float, "since": float, "personId": int|None}}
    未出现的座位一律视为空位。
    """
    now = float(ts if ts is not None else time.time())
    seats: list[dict] = []
    occupied_count = 0

    for seat in layout.get("seats", []):
        sid = seat.get("id")
        if not sid:
            continue
        raw = raw_seats.get(sid) or {}
        occupied = bool(raw.get("occupied", False))
        if occupied:
            occupied_count += 1
        seats.append(
            {
                "id": sid,
                "occupied": occupied,
                "confidence": round(float(raw.get("confidence", 0.0) or 0.0), 3),
                "since": float(raw.get("since", now) or now),
                "personId": raw.get("personId"),
            }
        )

    total = len(seats)
    return {
        "ts": now,
        "cameraId": layout.get("cameraId", ""),
        "source": source,
        "stats": {
            "total": total,
            "occupied": occupied_count,
            "free": total - occupied_count,
            "occupancyRate": round(occupied_count / total, 4) if total else 0.0,
        },
        "seats": seats,
    }
