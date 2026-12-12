"""SSE 测试：起一个真实 uvicorn，读第一事件后立即断开。

不用 TestClient 的流式接口，避免不同 httpx 版本下 read 阻塞。
"""

from __future__ import annotations

import contextlib
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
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


def _read_event_lines(resp, timeout: float = 5.0) -> list[str]:
    """读到第一个 ``data:`` 块结束，返回从 retry 到 data 的所有非空行。"""
    deadline = time.time() + timeout
    lines: list[str] = []
    data_seen = False
    while time.time() < deadline:
        raw = resp.readline()
        if not raw:
            raise AssertionError("SSE stream closed before first event")
        line = raw.decode("utf-8").strip()
        if not line:
            if data_seen:
                return lines
            continue
        lines.append(line)
        if line.startswith("data:"):
            data_seen = True
    raise AssertionError("timed out waiting for first SSE event")


def _get_json(base: str, path: str) -> dict:
    with urllib.request.urlopen(base + path, timeout=5.0) as resp:
        return json.loads(resp.read().decode("utf-8"))


@contextlib.contextmanager
def _running_app(monkeypatch, layout_file, settings, **overrides):
    """起一个真实 uvicorn，测试结束后关掉。"""
    from backend.app.main import app

    monkeypatch.setattr(settings, "seat_config", layout_file)
    monkeypatch.setattr(settings, "source", "mock")
    monkeypatch.setattr(settings, "push_interval", 0.05)
    for key, value in overrides.items():
        monkeypatch.setattr(settings, key, value)

    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = "http://127.0.0.1:" + str(port)
    try:
        _wait_ready(base)
        yield base
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)


def test_sse_first_frame_has_retry_and_id(monkeypatch, layout_file, settings):
    with _running_app(monkeypatch, layout_file, settings) as base:
        with urllib.request.urlopen(base + "/api/stream", timeout=5.0) as resp:
            lines = _read_event_lines(resp)

    assert any(line.startswith("retry:") for line in lines), lines
    ids = [line for line in lines if line.startswith("id: ")]
    assert ids, lines
    assert any(line.startswith("event: state") for line in lines), lines
    data_line = next(line for line in lines if line.startswith("data:"))
    payload = json.loads(data_line.split(":", 1)[1].strip())
    assert payload["version"] >= 1


def test_sse_replays_after_last_event_id(monkeypatch, layout_file, settings):
    with _running_app(monkeypatch, layout_file, settings) as base:
        deadline = time.time() + 5.0
        items: list[dict] = []
        while time.time() < deadline:
            items = _get_json(base, "/api/history?limit=5")["items"]
            if len(items) >= 2:
                break
            time.sleep(0.05)
        assert len(items) >= 2, "发布循环没有产出足够的快照"

        since = items[0]["version"]
        request = urllib.request.Request(
            base + "/api/stream", headers={"Last-Event-ID": str(since)}
        )
        ids: list[int] = []
        with urllib.request.urlopen(request, timeout=5.0) as resp:
            while len(ids) < 2:
                lines = _read_event_lines(resp)
                ids.extend(int(line[4:]) for line in lines if line.startswith("id: "))

    assert ids and ids[0] > since, ids
    assert ids == sorted(ids)


def test_sse_supports_multiple_concurrent_clients(monkeypatch, layout_file, settings):
    with _running_app(monkeypatch, layout_file, settings) as base:
        versions: list[int] = []
        errors: list[BaseException] = []

        def reader() -> None:
            try:
                with urllib.request.urlopen(base + "/api/stream", timeout=5.0) as resp:
                    lines = _read_event_lines(resp)
                data_line = next(line for line in lines if line.startswith("data:"))
                versions.append(json.loads(data_line.split(":", 1)[1].strip())["version"])
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=reader) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10.0)

        assert not errors, errors
        assert len(versions) == 8
        assert all(version >= 1 for version in versions)


def test_sse_slow_client_does_not_block_publish(monkeypatch, layout_file, settings):
    """不读数据的客户端只会自己丢帧，不能拖住发布循环和其他客户端。"""
    with _running_app(
        monkeypatch, layout_file, settings, push_interval=0.02
    ) as base:
        port = int(base.rsplit(":", 1)[1])
        slow = socket.create_connection(("127.0.0.1", port), timeout=5.0)
        slow.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024)
        try:
            slow.sendall(
                b"GET /api/stream HTTP/1.1\r\n"
                b"Host: 127.0.0.1\r\n"
                b"Accept: text/event-stream\r\n\r\n"
            )
            slow.recv(128)  # 只读状态行，之后故意不再读

            first = _get_json(base, "/api/state")["version"]
            time.sleep(1.0)
            second = _get_json(base, "/api/state")["version"]
            assert second > first, "慢客户端把发布循环拖住了"

            with urllib.request.urlopen(base + "/api/stream", timeout=5.0) as resp:
                lines = _read_event_lines(resp)
            assert any(line.startswith("data:") for line in lines)
        finally:
            slow.close()


def test_preflight_check_passes_sse_entry(monkeypatch, layout_file, settings):
    """答辩前检查不能因首帧多了 retry/id 而误报 SSE 失败。"""
    if sys.platform.startswith("win"):
        pytest.skip("preflight_check.sh 需要 bash")

    root = Path(__file__).resolve().parents[2]
    with _running_app(monkeypatch, layout_file, settings) as base:
        result = subprocess.run(
            ["bash", "scripts/demo/preflight_check.sh"],
            cwd=root,
            env={**os.environ, "BASE": base},
            capture_output=True,
            text=True,
            timeout=30,
        )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "PASS  SSE 首事件" in result.stdout, output


def test_sse_returns_503_over_client_limit(monkeypatch, layout_file, settings):
    from backend.app import routes
    from backend.app.sse import ClientLimiter

    monkeypatch.setattr(routes, "limiter", ClientLimiter(limit=1))

    with _running_app(monkeypatch, layout_file, settings) as base:
        with urllib.request.urlopen(base + "/api/stream", timeout=5.0) as first:
            first.readline()  # 等到服务端真正持有连接配额
            with pytest.raises(urllib.error.HTTPError) as excinfo:
                urllib.request.urlopen(base + "/api/stream", timeout=5.0)

    assert excinfo.value.code == 503
    assert excinfo.value.headers.get("Retry-After") == "5"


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
