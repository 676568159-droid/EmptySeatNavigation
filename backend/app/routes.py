"""REST + SSE 接口。契约见 ``docs/api.md``；本文件只新增能力，不改旧字段。

成员5 的改动集中在「可观测 + 不骗人」：
- ``/api/health`` 增加 ``degraded`` / ``sourceStatus`` / ``clients`` / ``latencyP95Ms``；
- 新增 ``/api/source``（数据源细节）、``/api/history``（版本回放）、
  ``/api/metrics``（JSON / Prometheus 文本）；
- ``/api/stream`` 支持 ``Last-Event-ID`` 断线补发、连接数上限、心跳与 ``retry`` 指令；
- ``/api/state`` 带上 ``X-Seat-Version`` 响应头，curl/测试都能直接看到版本。
"""

from __future__ import annotations

import time

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse

from .config import settings
from .metrics import metrics
from .runtime import runtime
from .sse import ClientLimiter, StreamSession, parse_last_event_id
from .store import store

router = APIRouter()

#: 全局 SSE 连接配额（进程级），超过直接 503，让客户端退避重连
limiter = ClientLimiter()

SSE_HEADERS = {
    "Cache-Control": "no-cache, no-store, must-revalidate",
    "X-Accel-Buffering": "no",
    "Connection": "keep-alive",
}


def _source_status() -> dict:
    source = runtime.source
    if source is None:
        return {"name": "none", "status": "starting", "stale": True, "degraded": True}
    try:
        return source.status()
    except Exception as exc:  # noqa: BLE001 - 状态查询失败也不能 500
        return {
            "name": runtime.source_name,
            "status": "error",
            "stale": True,
            "degraded": True,
            "error": repr(exc),
        }


def _is_degraded(status: dict) -> bool:
    return bool(status.get("degraded") or status.get("stale"))


# ---------------------------------------------------------------- 基础信息 --
@router.get("/health", summary="健康检查（含降级与延迟摘要）")
def health() -> dict:
    status = _source_status()
    snapshot = store.get()
    latency = metrics.window("publish_latency_ms").summary()
    return {
        "status": "degraded" if _is_degraded(status) else "ok",
        "source": runtime.source_name,
        "seats": len(runtime.layout.get("seats", [])),
        "uptime": round(time.time() - runtime.started_at, 1),
        "version": store.version,
        # -- 以下为增量字段，老调用方可以忽略 --
        "degraded": _is_degraded(status),
        "sourceStatus": status.get("status"),
        "sourceDetail": status.get("name"),
        "clients": store.subscriber_count,
        "snapshotAgeMs": (
            round((time.time() - float(snapshot.get("ts") or 0)) * 1000.0, 1)
            if snapshot.get("ts")
            else None
        ),
        "latencyP95Ms": latency.get("p95"),
        "historySize": len(store.history()),
    }


@router.get("/config", summary="座位布局（画面尺寸 + 座位多边形）")
def get_config() -> dict:
    return runtime.layout


@router.get("/state", summary="当前座位状态快照")
def get_state() -> JSONResponse:
    snapshot = store.get()
    return JSONResponse(
        content=snapshot,
        headers={
            "Cache-Control": "no-store",
            "X-Seat-Version": str(snapshot.get("version", 0)),
        },
    )


@router.get("/stats", summary="仅统计信息")
def get_stats() -> dict:
    return store.get().get("stats", {})


# ------------------------------------------------------------------ 可观测 --
@router.get("/source", summary="数据源状态（真实/模拟、是否断流、重连次数）")
def get_source() -> dict:
    status = _source_status()
    return {
        "source": runtime.source_name,
        "degraded": _is_degraded(status),
        "detail": status,
    }


@router.get("/history", summary="最近 N 条快照（按版本回放）")
def get_history(
    limit: int = Query(60, ge=1, le=1000, description="返回最新多少条"),
    since: int | None = Query(None, ge=0, description="只返回 version > since 的快照"),
) -> dict:
    items = store.history(since=since, limit=limit)
    return {
        "cameraId": runtime.layout.get("cameraId", ""),
        "source": runtime.source_name,
        "count": len(items),
        "latestVersion": store.version,
        "items": items,
    }


@router.get("/metrics", summary="运行指标（JSON 或 Prometheus 文本）", response_model=None)
def get_metrics(format: str = Query("json", pattern="^(json|prometheus)$")):
    if format == "prometheus":
        return PlainTextResponse(metrics.prometheus(), media_type="text/plain; version=0.0.4")
    payload = metrics.snapshot()
    payload["store"] = store.stats()
    payload["sse"] = {
        "limiter": limiter.status(),
        "subscribers": store.subscriber_status(),
    }
    payload["config"] = settings.describe()
    return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})


# --------------------------------------------------------------------- SSE --
@router.get("/stream", summary="SSE 实时推送（event: state，支持 Last-Event-ID）")
async def stream(request: Request):
    last_event_id = parse_last_event_id(request.headers.get("last-event-id"))
    if not limiter.acquire():
        return JSONResponse(
            content={
                "detail": "too many SSE clients",
                "active": limiter.active,
                "limit": limiter.limit,
            },
            status_code=503,
            headers={"Retry-After": "5"},
        )

    session = StreamSession(store, last_event_id=last_event_id)

    async def event_gen():
        try:
            async with session:
                async for chunk in session.events():
                    # 不断言 request.is_disconnected()：在 TestClient 等 ASGI 测试
                    # 传输里 receive() 不会主动返回 disconnect，会把生成器挂死。
                    # 真实断连由 StreamingResponse 取消本生成器，finally 负责清理。
                    yield chunk
        finally:
            limiter.release()

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream; charset=utf-8",
        headers=SSE_HEADERS,
    )
