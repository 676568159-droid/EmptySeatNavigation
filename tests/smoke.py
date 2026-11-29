"""冒烟测试：起一个真实的 uvicorn 服务，验证 API / SSE / 静态页面。

运行：
    python tests/smoke.py
"""

from __future__ import annotations

import json
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402

from backend.app.main import app  # noqa: E402

PORT = 8123
BASE = "http://127.0.0.1:" + str(PORT)


def get(path: str) -> tuple[int, str]:
    with urllib.request.urlopen(BASE + path, timeout=5) as resp:
        return resp.status, resp.read().decode("utf-8")


def wait_ready(timeout: float = 10.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if get("/api/health")[0] == 200:
                return
        except Exception:
            time.sleep(0.15)
    raise RuntimeError("server did not become ready")


def main() -> int:
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    checks: list[tuple[str, bool, str]] = []
    try:
        wait_ready()

        status, body = get("/api/health")
        health = json.loads(body)
        checks.append(("GET /api/health", status == 200 and health.get("status") == "ok", body[:120]))

        status, body = get("/api/config")
        layout = json.loads(body)
        checks.append(
            ("GET /api/config", status == 200 and len(layout.get("seats", [])) > 0,
             "seats=" + str(len(layout.get("seats", []))))
        )

        time.sleep(0.8)
        status, body = get("/api/state")
        snap = json.loads(body)
        stats = snap.get("stats", {})
        ok = (
            status == 200
            and stats.get("total", 0) == len(layout.get("seats", []))
            and len(snap.get("seats", [])) == stats.get("total", -1)
            and snap.get("version", 0) > 0
        )
        checks.append(("GET /api/state", ok, json.dumps(stats, ensure_ascii=False)))

        status, body = get("/api/stats")
        checks.append(("GET /api/stats", status == 200 and "free" in json.loads(body), body[:120]))

        # SSE：读第一个 event
        req = urllib.request.Request(BASE + "/api/stream")
        with urllib.request.urlopen(req, timeout=6) as resp:
            chunk = resp.read(400).decode("utf-8", "replace")
        checks.append(("GET /api/stream", "event: state" in chunk, chunk.replace("\n", " ")[:120]))

        with urllib.request.urlopen(BASE + "/", timeout=5) as resp:
            html = resp.read().decode("utf-8")
        checks.append(("GET /", "空位导航" in html, "index.html " + str(len(html)) + " bytes"))
    finally:
        server.should_exit = True
        thread.join(timeout=5)

    failed = 0
    for name, ok, detail in checks:
        print(("PASS  " if ok else "FAIL  ") + name + "  |  " + detail)
        failed += 0 if ok else 1
    print("")
    print("RESULT:", "ALL PASS" if failed == 0 else str(failed) + " FAILED")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
