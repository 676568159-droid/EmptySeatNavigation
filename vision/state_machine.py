"""座位状态机与防抖（视觉算法 B）。

本文件是完整实现，可直接放入仓库的 ``vision/`` 目录；项目根目录的
``state_machine.py`` 只是转发入口，方便 ``from state_machine import ...``。
现有 ``vision/pipeline.py`` 使用文件末尾的帧计数兼容类
:class:`SeatStateMachine`，新代码建议使用 :class:`SeatDebouncer` 与
:class:`SeatStateTracker`。

设计目标
--------
监控里的单帧检测会抖动：遮挡、误检、漏检、行人路过都会让「有人/无人」
在相邻帧之间跳变。直接按帧上报会让前端空位图闪烁，也会污染统计。

本模块为每个座位维护一个连续占用置信度 ``score``，并叠加三层约束：

1. 指数证据滤波：有人证据把 score 拉向 1，无人证据拉向 0；时间常数可分别
   设置（默认有人 0.35 s、无人 0.55 s）。
2. 双阈值滞回：score >= enter_threshold 才考虑置为 OCCUPIED；
   score <= exit_threshold 才考虑置为 EMPTY；中间区域保持原状态。
3. 持续时间确认 + 最小驻留：候选状态必须持续 enter_hold_s / exit_hold_s
   才真正切换，切换后 min_dwell_s 内不再反向，从而压掉短时闪烁。

状态
----
``UNKNOWN`` 启动/相机断流时的安全状态；``EMPTY`` 空位；``OCCUPIED`` 占用。
对外只上报状态变化事件，前端可按需全量拉取 snapshot。
"""

from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable, Mapping, Protocol


class SeatState(str, Enum):
    UNKNOWN = "unknown"
    EMPTY = "empty"
    OCCUPIED = "occupied"


class SeatEventType(str, Enum):
    OCCUPIED = "seat_occupied"
    VACATED = "seat_vacated"
    EMPTY = "seat_empty"
    UNKNOWN = "seat_unknown"
    STALE = "seat_stale"


@dataclass(frozen=True)
class SeatEvent:
    type: SeatEventType
    seat_id: str
    previous: SeatState
    current: SeatState
    at: float
    track_id: str | None = None
    confidence: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type.value,
            "seat_id": self.seat_id,
            "previous": self.previous.value,
            "current": self.current.value,
            "at": self.at,
            "track_id": self.track_id,
            "confidence": round(self.confidence, 4),
        }


@dataclass(frozen=True)
class SeatObservation:
    """单座位单帧观测。occupied=False 表示「本帧没有匹配到人」。"""

    seat_id: str
    occupied: bool
    confidence: float = 1.0
    track_id: str | None = None

    def __post_init__(self) -> None:
        conf = float(self.confidence)
        if not math.isfinite(conf):
            raise ValueError("confidence 必须是有限数")
        object.__setattr__(self, "confidence", max(0.0, min(1.0, conf)))
        if self.track_id is not None:
            object.__setattr__(self, "track_id", str(self.track_id))


@dataclass(frozen=True)
class StateMachineConfig:
    """防抖参数。默认值按 5~10 FPS 的食堂场景整定。"""

    enter_threshold: float = 0.65
    exit_threshold: float = 0.35
    enter_hold_s: float = 0.80
    exit_hold_s: float = 2.00
    min_dwell_s: float = 1.00
    tau_occupied_s: float = 0.35
    tau_empty_s: float = 0.55
    absence_confidence: float = 0.90
    stale_after_s: float = 3.00
    max_dt_s: float = 1.00
    initial_state: SeatState = SeatState.UNKNOWN
    initial_score: float = 0.50

    def __post_init__(self) -> None:
        if not 0.0 < self.exit_threshold < self.enter_threshold < 1.0:
            raise ValueError("必须满足 0 < exit_threshold < enter_threshold < 1")
        if self.enter_hold_s <= 0 or self.exit_hold_s <= 0:
            raise ValueError("enter_hold_s / exit_hold_s 必须大于 0")
        if self.min_dwell_s < 0:
            raise ValueError("min_dwell_s 不能为负")
        if self.tau_occupied_s <= 0 or self.tau_empty_s <= 0:
            raise ValueError("滤波时间常数必须大于 0")
        if not 0 <= self.absence_confidence <= 1:
            raise ValueError("absence_confidence 应在 [0, 1]")
        if self.stale_after_s <= 0 or self.max_dt_s <= 0:
            raise ValueError("stale_after_s / max_dt_s 必须大于 0")
        if not 0.0 <= self.initial_score <= 1.0:
            raise ValueError("initial_score 应在 [0, 1]")
        if isinstance(self.initial_state, str):
            object.__setattr__(self, "initial_state", SeatState(self.initial_state))


class _MatchLike(Protocol):
    seat_id: str
    match_confidence: float
    track_id: str | None


class SeatDebouncer:
    """单个座位的防抖状态机（时间/置信度驱动，推荐用于新流水线）。

    旧的 ``vision/pipeline.py`` 使用帧计数版本，见文件末尾的
    :class:`SeatStateMachine` 兼容实现。
    """

    def __init__(self, seat_id: str, config: StateMachineConfig | None = None) -> None:
        if not seat_id:
            raise ValueError("seat_id 不能为空")
        self.seat_id = seat_id
        self.config = config or StateMachineConfig()
        self.state: SeatState = self.config.initial_state
        self.score: float = self.config.initial_score
        self.track_id: str | None = None
        self.revision: int = 0

        self._last_update: float | None = None
        self._last_observation: float | None = None
        self._last_switch: float | None = None
        self._pending_state: SeatState | None = None
        self._pending_since: float | None = None

    # -- 只读属性 -----------------------------------------------------
    @property
    def last_observation(self) -> float | None:
        return self._last_observation

    @property
    def last_switch(self) -> float | None:
        return self._last_switch

    @property
    def state_confidence(self) -> float:
        """当前状态的可信度：占用看 score，空闲看 1-score。"""
        if self.state is SeatState.OCCUPIED:
            return max(0.0, min(1.0, self.score))
        if self.state is SeatState.EMPTY:
            return max(0.0, min(1.0, 1.0 - self.score))
        return 0.5

    # -- 内部 ---------------------------------------------------------
    def _clock(self, now: float | None) -> float:
        value = time.monotonic() if now is None else float(now)
        if not math.isfinite(value):
            raise ValueError("now 必须是有限数")
        if self._last_update is not None and value < self._last_update - 1e-6:
            raise ValueError(
                f"时间戳必须单调递增: seat={self.seat_id}, "
                f"last={self._last_update}, now={value}"
            )
        return value

    def _transition(
        self,
        new_state: SeatState,
        now: float,
        *,
        event_type: SeatEventType | None = None,
        track_id: str | None = None,
    ) -> SeatEvent:
        previous = self.state
        if new_state is previous:
            raise ValueError("状态未变化，不应触发切换")
        if event_type is None:
            if new_state is SeatState.OCCUPIED:
                event_type = SeatEventType.OCCUPIED
            elif new_state is SeatState.EMPTY:
                event_type = (
                    SeatEventType.VACATED
                    if previous is SeatState.OCCUPIED
                    else SeatEventType.EMPTY
                )
            else:
                event_type = SeatEventType.UNKNOWN

        self.state = new_state
        self.revision += 1
        self._last_switch = now
        self._pending_state = None
        self._pending_since = None
        if new_state is SeatState.OCCUPIED:
            self.track_id = track_id or self.track_id
        else:
            self.track_id = None

        return SeatEvent(
            type=event_type,
            seat_id=self.seat_id,
            previous=previous,
            current=new_state,
            at=now,
            track_id=self.track_id,
            confidence=self.state_confidence,
        )

    def _go_stale(self, now: float) -> SeatEvent | None:
        if self.state is SeatState.UNKNOWN:
            return None
        event = self._transition(
            SeatState.UNKNOWN, now, event_type=SeatEventType.STALE
        )
        self.score = self.config.initial_score
        self._last_switch = now
        return event

    # -- 对外 ---------------------------------------------------------
    def update(
        self,
        occupied: bool,
        confidence: float = 1.0,
        *,
        now: float | None = None,
        track_id: str | None = None,
    ) -> list[SeatEvent]:
        """输入一帧观测，返回本帧产生的状态事件（0~2 条）。"""
        now = self._clock(now)
        events: list[SeatEvent] = []

        if (
            self._last_observation is not None
            and now - self._last_observation > self.config.stale_after_s
            and self.state is not SeatState.UNKNOWN
        ):
            stale_event = self._go_stale(now)
            if stale_event is not None:
                events.append(stale_event)

        if self._last_update is None:
            dt = 0.0
            self._last_switch = now
        else:
            dt = min(max(0.0, now - self._last_update), self.config.max_dt_s)
        self._last_update = now
        self._last_observation = now

        conf = max(0.0, min(1.0, float(confidence)))
        target = 1.0 if occupied else 0.0
        tau = self.config.tau_occupied_s if occupied else self.config.tau_empty_s
        alpha = 1.0 - math.exp(-dt / tau) if dt > 0 else 0.0
        self.score += alpha * conf * (target - self.score)
        self.score = max(0.0, min(1.0, self.score))

        if occupied and track_id is not None:
            self.track_id = str(track_id)

        if self.score >= self.config.enter_threshold:
            desired = SeatState.OCCUPIED
        elif self.score <= self.config.exit_threshold:
            desired = SeatState.EMPTY
        else:
            desired = None

        if desired is None or desired is self.state:
            self._pending_state = None
            self._pending_since = None
            return events

        if desired is not self._pending_state:
            self._pending_state = desired
            self._pending_since = now

        assert self._pending_since is not None
        hold = (
            self.config.enter_hold_s
            if desired is SeatState.OCCUPIED
            else self.config.exit_hold_s
        )
        if now - self._pending_since < hold:
            return events

        if (
            self.state is not SeatState.UNKNOWN
            and self._last_switch is not None
            and now - self._last_switch < self.config.min_dwell_s
        ):
            return events

        events.append(
            self._transition(
                desired,
                now,
                event_type=(
                    SeatEventType.OCCUPIED
                    if desired is SeatState.OCCUPIED
                    else SeatEventType.VACATED
                ),
                track_id=track_id,
            )
        )
        return events

    def tick(self, now: float | None = None) -> list[SeatEvent]:
        """没有新帧时调用，用于相机断流后把座位置为 UNKNOWN。"""
        now = self._clock(now)
        if self._last_update is not None:
            self._last_update = now
        else:
            self._last_update = now
            self._last_switch = now
        if (
            self._last_observation is not None
            and now - self._last_observation > self.config.stale_after_s
            and self.state is not SeatState.UNKNOWN
        ):
            event = self._go_stale(now)
            return [event] if event is not None else []
        return []

    def snapshot(self, now: float | None = None) -> dict[str, Any]:
        clock = time.monotonic() if now is None else float(now)
        stable_for = None
        if self._last_switch is not None:
            stable_for = max(0.0, clock - self._last_switch)
        return {
            "seat_id": self.seat_id,
            "state": self.state.value,
            "confidence": round(self.state_confidence, 4),
            "score": round(self.score, 4),
            "since": self._last_switch,
            "stable_for_s": round(stable_for, 3) if stable_for is not None else None,
            "track_id": self.track_id,
            "revision": self.revision,
        }


class SeatStateTracker:
    """多座位状态机集合，负责把匹配结果转成座位状态与事件。"""

    def __init__(
        self,
        seat_ids: Iterable[str],
        config: StateMachineConfig | None = None,
        *,
        event_capacity: int = 1000,
    ) -> None:
        self.config = config or StateMachineConfig()
        self._machines: dict[str, SeatDebouncer] = {}
        self._events: deque[SeatEvent] = deque(maxlen=max(1, int(event_capacity)))
        for seat_id in seat_ids:
            self.register(seat_id)
        if not self._machines:
            raise ValueError("seat_ids 不能为空")

    # -- 座位管理 -----------------------------------------------------
    def register(self, seat_id: str) -> SeatDebouncer:
        if seat_id in self._machines:
            return self._machines[seat_id]
        machine = SeatDebouncer(seat_id, self.config)
        self._machines[seat_id] = machine
        return machine

    def unregister(self, seat_id: str) -> None:
        self._machines.pop(seat_id, None)

    @property
    def seat_ids(self) -> list[str]:
        return list(self._machines)

    @property
    def events(self) -> tuple[SeatEvent, ...]:
        return tuple(self._events)

    def drain_events(self) -> list[SeatEvent]:
        items = list(self._events)
        self._events.clear()
        return items

    # -- 更新 ---------------------------------------------------------
    @staticmethod
    def _coerce_match(item: Any) -> tuple[str, float, str | None]:
        """兼容 SeatMatch / 字典 / 带属性的轻量对象。"""
        if isinstance(item, Mapping):
            seat_id = str(item["seat_id"])
            conf = float(item.get("match_confidence", item.get("confidence", 1.0)))
            track = item.get("track_id")
            if track is None and isinstance(item.get("detection"), Mapping):
                track = item["detection"].get("track_id")
        else:
            seat_id = str(getattr(item, "seat_id"))
            conf = float(
                getattr(item, "match_confidence", getattr(item, "confidence", 1.0))
            )
            track = getattr(item, "track_id", None)
            if track is None:
                detection = getattr(item, "detection", None)
                track = getattr(detection, "track_id", None) if detection else None
        return seat_id, max(0.0, min(1.0, conf)), str(track) if track is not None else None

    def update(
        self,
        matches: Iterable[Any],
        *,
        now: float | None = None,
        observed_seat_ids: Iterable[str] | None = None,
    ) -> list[SeatEvent]:
        """把一帧匹配结果写入状态机。

        matches:
            匹配成功的座位（SeatMatch 或同构对象）。没有出现在 matches 里的
            已观测座位，按「无人」处理。
        observed_seat_ids:
            本帧实际有画面的座位。缺省 = 当前所有已注册座位。相机只覆盖部分
            区域时传入子集，其余座位不会被误判为空。
        """
        now = time.monotonic() if now is None else float(now)
        matched: dict[str, tuple[float, str | None]] = {}
        for item in matches:
            seat_id, conf, track = self._coerce_match(item)
            self.register(seat_id)
            old = matched.get(seat_id)
            if old is None or conf > old[0]:
                matched[seat_id] = (conf, track)

        if observed_seat_ids is None:
            observed = set(self._machines)
        else:
            observed = set(observed_seat_ids)
        observed.update(matched)

        events: list[SeatEvent] = []
        for seat_id in sorted(observed):
            machine = self.register(seat_id)
            if seat_id in matched:
                conf, track = matched[seat_id]
                new_events = machine.update(
                    True, confidence=conf, now=now, track_id=track
                )
            else:
                new_events = machine.update(
                    False, confidence=self.config.absence_confidence, now=now
                )
            events.extend(new_events)
        self._events.extend(events)
        return events

    def update_observations(
        self,
        observations: Iterable[SeatObservation],
        *,
        now: float | None = None,
    ) -> list[SeatEvent]:
        """直接输入逐座位观测，适合与其它算法/回放数据对接。"""
        now = time.monotonic() if now is None else float(now)
        events: list[SeatEvent] = []
        for observation in observations:
            machine = self.register(observation.seat_id)
            events.extend(
                machine.update(
                    observation.occupied,
                    confidence=observation.confidence,
                    now=now,
                    track_id=observation.track_id,
                )
            )
        self._events.extend(events)
        return events

    def tick(self, now: float | None = None) -> list[SeatEvent]:
        now = time.monotonic() if now is None else float(now)
        events: list[SeatEvent] = []
        for machine in self._machines.values():
            events.extend(machine.tick(now))
        self._events.extend(events)
        return events

    # -- 快照 ---------------------------------------------------------
    def summary(self) -> dict[str, Any]:
        counts = {state: 0 for state in SeatState}
        for machine in self._machines.values():
            counts[machine.state] += 1
        total = len(self._machines)
        decided = counts[SeatState.OCCUPIED] + counts[SeatState.EMPTY]
        return {
            "total": total,
            "occupied": counts[SeatState.OCCUPIED],
            "empty": counts[SeatState.EMPTY],
            "unknown": counts[SeatState.UNKNOWN],
            "occupancy_rate": (
                round(counts[SeatState.OCCUPIED] / decided, 4) if decided else 0.0
            ),
        }

    def state_map(self) -> dict[str, SeatState]:
        """当前逐座位状态，适合评估/内部聚合。"""
        return {seat_id: machine.state for seat_id, machine in self._machines.items()}

    def snapshot(self, now: float | None = None) -> dict[str, Any]:
        now = time.monotonic() if now is None else float(now)
        return {
            "timestamp": now,
            "summary": self.summary(),
            "seats": [machine.snapshot(now) for machine in self._machines.values()],
        }

    def reset(self) -> None:
        """恢复所有已配置座位的初始状态，保留座位集合。

        注意：不能直接清空 ``_machines``，否则 ``seat_ids`` 会变成空列表，
        后续 ``update()`` 也没有座位可更新。这里按当前座位 ID 重建状态机，
        已注册的座位（包括运行期动态注册的座位）都会保留。
        """
        seat_ids = list(self._machines)
        self._machines.clear()
        self._events.clear()
        for seat_id in seat_ids:
            self.register(seat_id)


# ---------------------------------------------------------------------------
# 兼容层：现有 vision/pipeline.py 使用的帧计数状态机
# ---------------------------------------------------------------------------


class SeatStateMachine:
    """多座位、按帧计数的滞回状态机（保持仓库原有调用方式）。

    现有 ``vision/pipeline.py`` 这样使用：

    ```python
    machine = SeatStateMachine(seat_ids, confirm_frames=3, release_frames=3)
    states = machine.update(occupied_ids, confidences, ts=time.time())
    ```

    为了不破坏已经跑通的视觉/后端链路，本类保留该签名与返回结构；
    新的时间/置信度防抖请使用 :class:`SeatDebouncer` +
    :class:`SeatStateTracker`。

    输出::

        {"A1": {"occupied": False, "confidence": 0.0, "since": 1764383998.0}}
    """

    def __init__(
        self,
        seat_ids: Iterable[str],
        confirm_frames: int = 3,
        release_frames: int = 3,
    ) -> None:
        self.confirm_frames = max(1, int(confirm_frames))
        self.release_frames = max(1, int(release_frames))
        now = time.time()
        self._state: dict[str, dict[str, Any]] = {
            str(sid): {
                "occupied": False,
                "confidence": 0.0,
                "since": now,
                "_streak": 0,
            }
            for sid in seat_ids
        }
        if not self._state:
            raise ValueError("seat_ids 不能为空")

    @property
    def seat_ids(self) -> list[str]:
        return list(self._state)

    def update(
        self,
        occupied_ids: Iterable[str],
        confidences: Mapping[str, float] | None = None,
        ts: float | None = None,
    ) -> dict[str, dict[str, Any]]:
        """输入本帧占用座位集合，返回逐座位状态。"""
        now = float(ts if ts is not None else time.time())
        occupied = {str(sid) for sid in occupied_ids}
        confidences = confidences or {}

        for sid, state in self._state.items():
            seen = sid in occupied
            if seen:
                state["confidence"] = round(float(confidences.get(sid, 0.0)), 3)

            # 与当前状态一致：清零连续计数。
            if seen == state["occupied"]:
                state["_streak"] = 0
                continue

            state["_streak"] += 1 if seen else -1
            crossed = (
                state["_streak"] >= self.confirm_frames
                if seen
                else state["_streak"] <= -self.release_frames
            )
            if crossed:
                state["occupied"] = seen
                state["since"] = now
                state["_streak"] = 0
                if not seen:
                    state["confidence"] = 0.0

        return {
            sid: {
                "occupied": bool(state["occupied"]),
                "confidence": float(state["confidence"]),
                "since": float(state["since"]),
            }
            for sid, state in self._state.items()
        }


# ---------------------------------------------------------------------------
# 演示：单座位状态机
# ---------------------------------------------------------------------------


def _demo() -> None:  # pragma: no cover - 手动运行
    machine = SeatDebouncer("T01-A1")
    for step in range(20):
        occupied = 5 <= step < 12
        events = machine.update(occupied, 0.95, now=step * 0.2, track_id="P1")
        for event in events:
            print(event.to_dict())
    print(machine.snapshot(now=4.0))


if __name__ == "__main__":  # pragma: no cover
    _demo()
