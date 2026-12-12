"""测试公共 fixture。

所有 fixture 都只依赖仓库内的模块，不需要摄像头、模型或 GPU。
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _blank_snapshot() -> dict:
    return {
        "ts": 0.0,
        "version": 0,
        "cameraId": "",
        "source": "",
        "stats": {"total": 0, "occupied": 0, "free": 0, "occupancyRate": 0.0},
        "seats": [],
    }


@pytest.fixture(autouse=True)
def reset_store():
    """StateStore 是模块级单例，测试之间必须重置版本号。"""
    from backend.app.store import store

    with store._lock:  # noqa: SLF001 - 测试隔离需要
        store._snapshot = _blank_snapshot()  # noqa: SLF001
    yield


@pytest.fixture
def layout() -> dict:
    """4 个座位的小型布局，坐标与 config/seats.json 同构。"""
    return {
        "cameraId": "test-camera",
        "image": {"width": 1000, "height": 800},
        "seats": [
            {
                "id": "A1",
                "label": "A1",
                "zone": "A",
                "center": [100.0, 100.0],
                "polygon": [[50.0, 50.0], [150.0, 50.0], [150.0, 150.0], [50.0, 150.0]],
            },
            {
                "id": "A2",
                "label": "A2",
                "zone": "A",
                "center": [300.0, 100.0],
                "polygon": [
                    [250.0, 50.0],
                    [350.0, 50.0],
                    [350.0, 150.0],
                    [250.0, 150.0],
                ],
            },
            {
                "id": "B1",
                "label": "B1",
                "zone": "B",
                "center": [100.0, 350.0],
                "polygon": [
                    [50.0, 300.0],
                    [150.0, 300.0],
                    [150.0, 400.0],
                    [50.0, 400.0],
                ],
            },
            {
                "id": "B2",
                "label": "B2",
                "zone": "B",
                "center": [300.0, 350.0],
                "polygon": [
                    [250.0, 300.0],
                    [350.0, 300.0],
                    [350.0, 400.0],
                    [250.0, 400.0],
                ],
            },
        ],
    }


@pytest.fixture
def layout_file(tmp_path: Path, layout: dict) -> Path:
    path = tmp_path / "seats.json"
    path.write_text(json.dumps(layout, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def settings():
    from backend.app.config import settings as app_settings

    return app_settings


@pytest.fixture
def client(monkeypatch, layout_file: Path, settings):
    """默认 mock 数据源的 TestClient，生命周期内会启动后台发布循环。"""
    from fastapi.testclient import TestClient

    from backend.app.main import app

    monkeypatch.setattr(settings, "seat_config", layout_file)
    monkeypatch.setattr(settings, "source", "mock")
    monkeypatch.setattr(settings, "push_interval", 0.05)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def file_client(monkeypatch, layout_file: Path, tmp_path: Path, settings):
    """file 数据源的 TestClient，返回 (client, state_file)。"""
    from fastapi.testclient import TestClient

    from backend.app.main import app

    state_file = tmp_path / "state.json"
    monkeypatch.setattr(settings, "seat_config", layout_file)
    monkeypatch.setattr(settings, "source", "file")
    monkeypatch.setattr(settings, "state_file", state_file)
    monkeypatch.setattr(settings, "push_interval", 0.05)
    with TestClient(app) as test_client:
        yield test_client, state_file


@pytest.fixture
def wait_until():
    """轮询等待，返回 predicate 的首次真值；超时返回 None。"""

    def _wait(predicate, timeout: float = 2.0, interval: float = 0.02):
        deadline = time.time() + timeout
        while time.time() < deadline:
            value = predicate()
            if value:
                return value
            time.sleep(interval)
        return None

    return _wait
