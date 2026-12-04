"""模拟器：契约结构、统计一致、饭点因子。"""

from __future__ import annotations

import time

from backend.app.simulator import Simulator


def test_tick_returns_contract_snapshot(layout):
    sim = Simulator(layout, seed=42, occupancy=0.5)
    snap = sim.tick()

    assert snap["cameraId"] == "test-camera"
    assert snap["source"] == "mock"
    assert snap["stats"]["total"] == 4
    assert len(snap["seats"]) == 4
    assert snap["stats"]["free"] + snap["stats"]["occupied"] == 4
    assert 0.0 <= snap["stats"]["occupancyRate"] <= 1.0


def test_meal_factor_is_higher_at_lunch():
    lunch = time.mktime((2026, 1, 1, 12, 10, 0, 0, 0, -1))
    afternoon = time.mktime((2026, 1, 1, 15, 0, 0, 0, 0, -1))
    assert Simulator._meal_factor(lunch) > Simulator._meal_factor(afternoon)
