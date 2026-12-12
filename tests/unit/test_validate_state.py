"""state.json 校验脚本的计数类型测试。"""

from __future__ import annotations

from scripts.data.validate_state import validate


def _state(**stats: object) -> dict:
    payload = {"total": 1, "free": 0, "occupied": 1, "occupancyRate": 1.0}
    payload.update(stats)
    return {
        "seats": [{"id": "s1", "occupied": True, "confidence": 0.9}],
        "stats": payload,
    }


def test_valid_state_passes() -> None:
    assert validate(_state()) == []


def test_boolean_total_is_rejected() -> None:
    errors = validate(_state(total=True))
    assert errors
    assert any("stats.total" in error for error in errors)


def test_boolean_free_is_rejected() -> None:
    assert validate(_state(free=False))


def test_boolean_occupied_is_rejected() -> None:
    assert validate(_state(occupied=True))
