"""快照组装：stats 与 seats 必须保持一致。"""

from __future__ import annotations

from backend.app.snapshot import build_snapshot


def test_build_snapshot_counts_and_order(layout):
    raw = {
        "A1": {
            "occupied": True,
            "confidence": 0.9,
            "since": 90.0,
            "personId": 7,
        },
        "A2": {
            "occupied": False,
            "confidence": 0.0,
            "since": 80.0,
            "personId": None,
        },
    }
    snap = build_snapshot(layout, raw, ts=100.0, source="unit")

    assert snap["ts"] == 100.0
    assert snap["cameraId"] == "test-camera"
    assert snap["source"] == "unit"
    assert snap["stats"] == {
        "total": 4,
        "occupied": 1,
        "free": 3,
        "occupancyRate": 0.25,
    }
    assert [seat["id"] for seat in snap["seats"]] == ["A1", "A2", "B1", "B2"]

    by_id = {seat["id"]: seat for seat in snap["seats"]}
    assert by_id["A1"]["occupied"] is True
    assert by_id["A1"]["confidence"] == 0.9
    assert by_id["A1"]["personId"] == 7
    assert by_id["B1"]["occupied"] is False
    assert by_id["B1"]["confidence"] == 0.0
    assert by_id["B1"]["since"] == 100.0


def test_build_snapshot_empty_layout():
    snap = build_snapshot({}, {}, ts=1.0)
    assert snap["stats"] == {
        "total": 0,
        "occupied": 0,
        "free": 0,
        "occupancyRate": 0.0,
    }
    assert snap["seats"] == []


def test_build_snapshot_ignores_unknown_raw_seats(layout):
    snap = build_snapshot(layout, {"Z9": {"occupied": True}}, ts=1.0)
    assert snap["stats"]["occupied"] == 0
    assert all(seat["id"] != "Z9" for seat in snap["seats"])
