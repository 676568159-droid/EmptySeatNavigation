"""状态机：连续 N 帧确认、释放、防闪烁、时间戳与置信度。"""

from __future__ import annotations

from vision.state_machine import SeatStateMachine


def test_initial_state_is_empty():
    sm = SeatStateMachine(["A1"], confirm_frames=3, release_frames=3)
    state = sm.update(set(), {}, ts=100.0)
    assert state["A1"]["occupied"] is False
    assert state["A1"]["confidence"] == 0.0


def test_requires_confirm_frames_to_become_occupied():
    sm = SeatStateMachine(["A1"], confirm_frames=3, release_frames=3)
    assert sm.update({"A1"}, {"A1": 0.8}, ts=1.0)["A1"]["occupied"] is False
    assert sm.update({"A1"}, {"A1": 0.8}, ts=2.0)["A1"]["occupied"] is False
    state = sm.update({"A1"}, {"A1": 0.8}, ts=3.0)
    assert state["A1"]["occupied"] is True
    assert state["A1"]["since"] == 3.0
    assert state["A1"]["confidence"] == 0.8


def test_requires_release_frames_to_become_free():
    sm = SeatStateMachine(["A1"], confirm_frames=1, release_frames=3)
    assert sm.update({"A1"}, {"A1": 0.9}, ts=1.0)["A1"]["occupied"] is True
    assert sm.update(set(), {}, ts=2.0)["A1"]["occupied"] is True
    assert sm.update(set(), {}, ts=3.0)["A1"]["occupied"] is True
    state = sm.update(set(), {}, ts=4.0)
    assert state["A1"]["occupied"] is False
    assert state["A1"]["since"] == 4.0
    assert state["A1"]["confidence"] == 0.0


def test_flicker_does_not_change_state():
    sm = SeatStateMachine(["A1"], confirm_frames=3, release_frames=3)
    for i in range(20):
        occupied = {"A1"} if i % 2 == 0 else set()
        state = sm.update(occupied, {"A1": 0.8}, ts=float(i))
        assert state["A1"]["occupied"] is False


def test_unknown_seat_id_is_ignored():
    sm = SeatStateMachine(["A1"], confirm_frames=1, release_frames=1)
    state = sm.update({"Z9"}, {"Z9": 0.99}, ts=1.0)
    assert list(state) == ["A1"]
    assert state["A1"]["occupied"] is False


def test_confirm_frames_is_at_least_one():
    sm = SeatStateMachine(["A1"], confirm_frames=0, release_frames=0)
    state = sm.update({"A1"}, {"A1": 0.5}, ts=1.0)
    assert state["A1"]["occupied"] is True
