"""应用入口：挂载 API、静态前端，并在后台持续发布座位状态。

启动（项目根目录，任选其一）：
    python -m backend                 # 推荐：读环境变量/命令行参数，起 uvicorn
    python -m uvicorn backend.app.main:app --reload --port 8000

成员5 在骨架之上补的三件事：
1. 发布循环不吞异常：失败计数进 ``/api/metrics``，不会静默停更；
2. 每秒一次"看门狗"巡检数据源，断流/降级写进 ``/api/health``；
3. 关停时按顺序 cancel 任务 → 停数据源 → 停 SSE 订阅者。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from .config import FRONTEND_DIR, load_layout, settings
from .metrics import metrics
from .routes import router
from .runtime import runtime
from .snapshot import build_snapshot
from .sources import build_source
from .store import store

LOG_LEVEL = getattr(logging, settings.log_level, logging.INFO)
logging.basicConfig(
    level=LOG_LEVEL,
    format="%(asctime)s %(levelname)-7s %(name)s | %(message)s",
)
log = logging.getLogger("seat.main")


def _source_status() -> dict:
    source = runtime.source
    if source is None:
        return {"status": "starting", "stale": True, "degraded": True}
    try:
        return source.status()
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "stale": True, "degraded": True, "error": repr(exc)}


async def _publish_loop() -> None:
    """按 ``PUSH_INTERVAL`` 拉数据源并推进版本号。"""
    loop_count = 0
    while True:
        started = time.perf_counter()
        loop_count += 1
        try:
            source = runtime.source
            if source is not None:
                snapshot = await asyncio.to_thread(source.poll)
                if snapshot:
                    store.publish(snapshot)
                else:
                    store.skip()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 单轮失败不能杀死发布循环
            metrics.inc("publish_loop_errors_total")
            log.exception("publish loop error")
        metrics.inc("publish_cycles_total")
        metrics.gauge("publish_loop_last_ms", (time.perf_counter() - started) * 1000.0)
        elapsed = time.perf_counter() - started
        await asyncio.sleep(max(0.02, settings.push_interval - elapsed))


async def _watchdog_loop() -> None:
    """每秒巡检一次数据源，把降级状态挂到 runtime 与指标上。"""
    last_state: str | None = None
    while True:
        try:
            status = await asyncio.to_thread(_source_status)
            runtime.source_status = status
            runtime.degraded = bool(status.get("degraded") or status.get("stale"))
            metrics.gauge("source_ok", 0.0 if runtime.degraded else 1.0)
            metrics.gauge("source_stale", 1.0 if status.get("stale") else 0.0)
            state = str(status.get("status"))
            if state != last_state:
                last_state = state
                if runtime.degraded:
                    log.warning(
                        "source %s is %s: %s",
                        runtime.source_name,
                        state,
                        status.get("reason") or status.get("lastError") or "",
                    )
                else:
                    log.info("source %s is %s", runtime.source_name, state)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("watchdog error")
        await asyncio.sleep(1.0)


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    for line in settings.log_lines():
        log.info("config %s", line)
    for error in settings.errors:
        log.warning("config fallback: %s", error)

    runtime.layout = load_layout()
    runtime.source = build_source(runtime.layout)
    runtime.source_name = getattr(runtime.source, "name", "unknown")
    runtime.started_at = time.time()
    runtime.source_status = _source_status()
    runtime.degraded = bool(
        runtime.source_status.get("degraded") or runtime.source_status.get("stale")
    )
    metrics.reset()
    metrics.gauge("seats_total", len(runtime.layout.get("seats", [])))

    # 版本号起点用启动时刻，保证重启后也不会回退（前端据 version 判新旧）
    seeded = store.seed_version()
    log.info("version seeded at %d", seeded)

    # 先放一条空快照，保证前端首帧就有合法结构（version 从 1 开始）
    store.publish(build_snapshot(runtime.layout, {}, source=runtime.source_name))
    log.info(
        "source=%s seats=%d config=%s degraded=%s",
        runtime.source_name,
        len(runtime.layout.get("seats", [])),
        settings.seat_config,
        runtime.degraded,
    )

    publish_task = asyncio.create_task(_publish_loop(), name="seat-publish")
    watchdog_task = asyncio.create_task(_watchdog_loop(), name="seat-watchdog")
    try:
        yield
    finally:
        for task in (publish_task, watchdog_task):
            task.cancel()
        for task in (publish_task, watchdog_task):
            with contextlib.suppress(asyncio.CancelledError):
                await task
        stop = getattr(runtime.source, "stop", None)
        if callable(stop):
            try:
                await asyncio.to_thread(stop)
            except Exception:  # noqa: BLE001
                log.exception("source stop failed")
        store.reset()
        log.info("shutdown complete")


def create_app() -> FastAPI:
    app = FastAPI(
        title="EmptySeatNavigation API",
        description="食堂空位实时分布：座位布局、状态快照、SSE 推送、运行指标",
        version="0.2.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Seat-Version"],
    )

    app.include_router(router, prefix="/api")

    frontend = Path(FRONTEND_DIR)
    if frontend.is_dir():
        app.mount("/static", StaticFiles(directory=str(frontend)), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        page = frontend / "index.html"
        if not page.exists():
            return Response("frontend/index.html not found", status_code=500)
        return FileResponse(page)

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return Response(status_code=204)

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict:
        return {"status": "degraded" if runtime.degraded else "ok"}

    @app.get("/metrics", include_in_schema=False)
    def prometheus() -> PlainTextResponse:
        return PlainTextResponse(
            metrics.prometheus(), media_type="text/plain; version=0.0.4"
        )

    return app


app = create_app()
