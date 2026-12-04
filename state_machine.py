"""状态机入口（算法 B）。

为了兼容成员 2 的 ``vision/pipeline.py``，完整实现在
``vision/state_machine.py``；本文件只做顶层转发，便于在项目根目录直接::

    from state_machine import SeatStateTracker

这样视觉流水线、评测脚本和新旧调用方共享同一份实现，不会出现两套状态。
"""

from vision.state_machine import (  # noqa: F401
    SeatDebouncer,
    SeatEvent,
    SeatEventType,
    SeatObservation,
    SeatState,
    SeatStateMachine,
    SeatStateTracker,
    StateMachineConfig,
)

__all__ = [
    "SeatDebouncer",
    "SeatEvent",
    "SeatEventType",
    "SeatObservation",
    "SeatState",
    "SeatStateMachine",
    "SeatStateTracker",
    "StateMachineConfig",
]
