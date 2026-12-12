"""成员5 新增后端能力的跨层契约测试。

这些用例走真实 FastAPI 生命周期（lifespan + 发布循环 + 数据源），
不重复 ``backend/tests`` 里对单个模块的单元测试，重点验证
「接口返回的字段」与「数据源/存储/指标 的实际状态」是一致的。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.snapshot import build_snapshot


def _write_state(path: Path, data: dict) -> None:
    """原子写入 state.json，并把 mtime 抬到当前时刻，避免被判成 stale。"""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    stamp = time.time() + 1.0
    os.utime(path, (stamp, stamp))


def test_history_contract(client, wait_until):
    first = client.get("/api/state").json()["version"]
    assert wait_until(
        lambda: client.get("/api/state").json()["version"] > first + 2,
        timeout=2.0,
    )

    payload = client.get("/api/history", params={"limit": 3}).json()
    assert set(payload) == {"cameraId", "source", "count", "latestVersion", "items"}
    assert payload["source"] == "mock"
    assert payload["count"] == len(payload["items"]) <= 3
    assert payload["latestVersion"] >= payload["items"][-1]["version"]

    versions = [item["version"] for item in payload["items"]]
    assert versions == sorted(versions)

    # items 与 /api/state 完全同构，前端可以复用同一套渲染逻辑
    state = client.get("/api/state").json()
    assert set(payload["items"][-1]) == set(state)


def test_history_since_filters_by_version(client, wait_until):
    first = client.get("/api/state").json()["version"]
    assert wait_until(
        lambda: client.get("/api/state").json()["version"] > first + 2,
        timeout=2.0,
    )

    recent = client.get("/api/history", params={"limit": 5}).json()["items"]
    since = recent[0]["version"]

    filtered = client.get("/api/history", params={"since": since}).json()["items"]
    assert filtered, "since 之后应至少还能取到当前最新快照"
    assert all(item["version"] > since for item in filtered)

    # limit 在 since 过滤之后生效
    limited = client.get("/api/history", params={"since": since, "limit": 1}).json()
    assert limited["count"] == 1


def test_metrics_contract_and_prometheus(client):
    payload = client.get("/api/metrics").json()
    for key in (
        "uptime",
        "windowSeconds",
        "counters",
        "gauges",
        "windows",
        "store",
        "sse",
        "config",
    ):
        assert key in payload, key

    assert payload["config"]["source"] == "mock"
    assert payload["store"]["version"] >= 1
    assert payload["store"]["historySize"] >= 1
    assert payload["sse"]["limiter"]["limit"] >= 1

    text_response = client.get("/api/metrics", params={"format": "prometheus"})
    assert text_response.status_code == 200
    assert text_response.headers["content-type"].startswith("text/plain")
    prometheus = text_response.text
    assert "seat_publish_total" in prometheus
    assert "seat_sse_clients" in prometheus

    # 根路径 /metrics 直接给抓取端用，内容应与 ?format=prometheus 同源
    root = client.get("/metrics")
    assert root.status_code == 200
    assert "seat_publish_total" in root.text


def test_source_contract_reports_simulation(client, wait_until):
    data = client.get("/api/source").json()
    assert data["source"] == "mock"
    assert data["degraded"] is False

    detail = data["detail"]
    assert detail["name"] == "mock"
    assert detail["simulated"] is True
    assert detail["status"] == "ok"
    assert detail["stale"] is False

    ticks = detail["ticks"]
    assert wait_until(
        lambda: client.get("/api/source").json()["detail"]["ticks"] > ticks,
        timeout=2.0,
    )


def test_file_source_degrades_until_state_file_is_fresh(
    file_client, layout, wait_until
):
    """断流时 /api/health 与 /api/source 必须同时说"我不可信"。"""
    client, state_file = file_client

    health = client.get("/api/health").json()
    assert health["degraded"] is True
    assert health["status"] == "degraded"
    assert health["sourceStatus"] == "missing"

    source = client.get("/api/source").json()
    assert source["source"] == "file"
    assert source["degraded"] is True
    assert source["detail"]["simulated"] is False
    assert source["detail"]["status"] == "missing"

    snapshot = build_snapshot(
        layout,
        {"A1": {"occupied": True, "confidence": 0.9, "since": 100.0, "personId": 1}},
        ts=time.time(),
        source="vision",
    )
    _write_state(state_file, snapshot)

    assert wait_until(
        lambda: client.get("/api/health").json()["degraded"] is False,
        timeout=2.0,
    )
    health = client.get("/api/health").json()
    assert health["status"] == "ok"
    assert health["sourceStatus"] == "ok"

    source = client.get("/api/source").json()
    assert source["degraded"] is False
    assert source["detail"]["fileAgeSeconds"] is not None


def test_vision_init_failure_is_visible_as_degraded(
    monkeypatch, layout_file, settings
):
    """vision 初始化失败会降级到 mock，但必须在大屏接口上说清楚。"""
    from backend.app import sources
    from backend.app.main import create_app

    def boom(layout):  # noqa: ANN001, ARG001
        raise RuntimeError("no opencv in test")

    monkeypatch.setattr(sources, "VisionSource", boom)
    monkeypatch.setattr(settings, "allow_mock_fallback", True)
    monkeypatch.setattr(settings, "seat_config", layout_file)
    monkeypatch.setattr(settings, "source", "vision")
    monkeypatch.setattr(settings, "push_interval", 0.05)

    with TestClient(create_app()) as client:
        health = client.get("/api/health").json()
        assert health["source"] == "mock"
        assert health["degraded"] is True
        assert health["status"] == "degraded"

        source = client.get("/api/source").json()
        assert source["source"] == "mock"
        assert source["degraded"] is True
        assert source["detail"]["simulated"] is True
        assert "no opencv in test" in source["detail"]["fallbackReason"]


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__]))
