"""应用入口：挂载 API、静态前端，并在后台持续发布座位状态。

启动（项目根目录）：
    python -m uvicorn backend.app.main:app --reload --port 8000
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from .config import FRONTEND_DIR, load_layout, settings
from .routes import router
from .runtime import runtime
from .snapshot import build_snapshot
from .sources import build_source
from .store import store

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s | %(message)s",
)
log = logging.getLogger("seat.main")


async def _publish_loop() -> None:
    while True:
        started = time.perf_counter()
        try:
            source = runtime.source
            if source is not None:
                snap = await asyncio.to_thread(source.poll)
                if snap:
                    store.publish(snap)
        except Exception:  # noqa: BLE001
            log.exception("publish loop error")
        elapsed = time.perf_counter() - started
        await asyncio.sleep(max(0.05, settings.push_interval - elapsed))


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    runtime.layout = load_layout()
    runtime.source = build_source(runtime.layout)
    runtime.source_name = getattr(runtime.source, "name", "unknown")
    runtime.started_at = time.time()
    store.publish(build_snapshot(runtime.layout, {}, source=runtime.source_name))
    log.info(
        "source=%s seats=%d config=%s",
        runtime.source_name,
        len(runtime.layout.get("seats", [])),
        settings.seat_config,
    )

    task = asyncio.create_task(_publish_loop(), name="seat-publish")
    try:
        yield
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        stop = getattr(runtime.source, "stop", None)
        if callable(stop):
            stop()


app = FastAPI(
    title="EmptySeatNavigation API",
    description="食堂空位实时分布：座位布局、状态快照、SSE 推送",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router, prefix="/api")
app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/", include_in_schema=False)
def index():
    page = Path(FRONTEND_DIR) / "index.html"
    if not page.exists():
        return Response("frontend/index.html not found", status_code=500)
    return FileResponse(page)


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)


@app.get("/healthz", include_in_schema=False)
def healthz() -> dict:
    return {"status": "ok"}
