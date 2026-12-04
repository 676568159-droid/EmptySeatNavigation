"""API 契约测试：不依赖真实摄像头或模型。"""

from __future__ import annotations


def test_health(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["source"] == "mock"
    assert data["seats"] == 4
    assert data["version"] >= 0


def test_config_and_state_contract(client):
    layout = client.get("/api/config").json()
    state = client.get("/api/state").json()

    assert len(layout["seats"]) == 4
    assert state["cameraId"] == layout["cameraId"] == "test-camera"
    assert state["stats"]["total"] == len(layout["seats"])
    assert len(state["seats"]) == state["stats"]["total"]
    assert state["stats"]["occupied"] + state["stats"]["free"] == state["stats"]["total"]

    config_ids = {seat["id"] for seat in layout["seats"]}
    state_ids = {seat["id"] for seat in state["seats"]}
    assert config_ids == state_ids

    for seat in state["seats"]:
        assert set(seat) == {"id", "occupied", "confidence", "since", "personId"}
        assert isinstance(seat["occupied"], bool)
        assert 0.0 <= seat["confidence"] <= 1.0
        assert seat["since"] <= state["ts"]


def test_stats_matches_state(client):
    state = client.get("/api/state").json()
    stats = client.get("/api/stats").json()
    assert stats == state["stats"]


def test_state_version_increases(client, wait_until):
    first = client.get("/api/state").json()["version"]
    assert first >= 1
    assert wait_until(
        lambda: client.get("/api/state").json()["version"] > first,
        timeout=2.0,
    )


def test_static_routes(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/favicon.ico").status_code == 204
    assert client.get("/").status_code == 200
    assert "text/html" in client.get("/").headers["content-type"]
    assert client.get("/static/app.js").status_code == 200


def test_unknown_route_returns_404(client):
    assert client.get("/api/does-not-exist").status_code == 404
