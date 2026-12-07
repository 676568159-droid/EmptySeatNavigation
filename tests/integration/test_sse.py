"""SSE 测试：起一个真实 uvicorn，读第一事件后立即断开。

不用 TestClient 的流式接口，避免不同 httpx 版本下 read 阻塞。
"""

from __future__ import annotations

import json
import socket
import threading
import time
import urllib.request

import uvicorn


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_ready(base: str, timeout: float = 5.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(base + "/api/health", timeout=1.0) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.05)
    raise RuntimeError("uvicorn did not become ready")


def _read_first_event(resp, timeout: float = 5.0) -> tuple[str | None, str | None]:
    """跳过 retry/id/心跳注释，读到第一个完整事件块。"""
    deadline = time.time() + timeout
    event = None
    data = None
    while time.time() < deadline:
        raw = resp.readline()
        if not raw:
            raise AssertionError("SSE stream closed before first event")
        line = raw.decode("utf-8").strip()
        if line.startswith("event:"):
            event = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data = line.split(":", 1)[1].strip()
        elif not line and (event or data):
            return event, data
    raise AssertionError("timed out waiting for first SSE event")


def test_sse_first_event(monkeypatch, layout_file, settings):
    from backend.app.main import app

    monkeypatch.setattr(settings, "seat_config", layout_file)
    monkeypatch.setattr(settings, "source", "mock")
    monkeypatch.setattr(settings, "push_interval", 0.05)

    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base = "http://127.0.0.1:" + str(port)
    try:
        _wait_ready(base)
        with urllib.request.urlopen(base + "/api/stream", timeout=5.0) as resp:
            event, data = _read_first_event(resp)

        assert event == "state"
        assert data is not None
        payload = json.loads(data)
        assert payload["version"] >= 1
        assert payload["stats"]["total"] == 4
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
