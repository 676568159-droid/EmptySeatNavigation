"""REST + SSE 接口。契约见 docs/api.md。"""

from __future__ import annotations

import asyncio
import json
import time

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from .config import settings
from .runtime import runtime
from .store import store

router = APIRouter()


@router.get("/health", summary="健康检查")
def health() -> dict:
    return {
        "status": "ok",
        "source": runtime.source_name,
        "seats": len(runtime.layout.get("seats", [])),
        "uptime": round(time.time() - runtime.started_at, 1),
        "version": store.version,
    }


@router.get("/config", summary="座位布局（画面尺寸 + 座位多边形）")
def get_config() -> dict:
    return runtime.layout


@router.get("/state", summary="当前座位状态快照")
def get_state() -> dict:
    return store.get()


@router.get("/stats", summary="仅统计信息")
def get_stats() -> dict:
    return store.get().get("stats", {})


@router.get("/stream", summary="SSE 实时推送（event: state）")
async def stream(request: Request) -> StreamingResponse:
    async def event_gen():
        last = -1
        idle = 0
        # 首个事件立即推送，减少前端等待
        while True:
            if await request.is_disconnected():
                break
            snap = store.get()
            version = int(snap.get("version", 0))
            if version > 0 and version != last:
                last = version
                idle = 0
                payload = json.dumps(snap, ensure_ascii=False)
                yield "event: state\ndata: " + payload + "\n\n"
            else:
                idle += 1
                if idle >= 30:  # 约 15s 一次心跳
                    idle = 0
                    yield ": ping\n\n"
            await asyncio.sleep(0.5)

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
