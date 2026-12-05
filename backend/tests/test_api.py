"""接口测试：用 FastAPI TestClient 走真实路由（mock 数据源，不碰摄像头）。

没装 fastapi/httpx 时整组跳过，保证 ``python -m unittest`` 在任何机器上都能跑。
"""

from __future__ import annotations

import json
import unittest

try:  # pragma: no cover - 依赖探测
    from fastapi.testclient import TestClient

    HAS_FASTAPI = True
except Exception:  # noqa: BLE001
    HAS_FASTAPI = False


@unittest.skipUnless(HAS_FASTAPI, "fastapi/httpx 未安装")
class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from backend.app.main import create_app

        cls._ctx = TestClient(create_app())
        cls.client = cls._ctx.__enter__()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._ctx.__exit__(None, None, None)

    def test_health(self) -> None:
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        for key in ("status", "source", "seats", "uptime", "version"):
            self.assertIn(key, data)
        self.assertEqual(data["source"], "mock")
        self.assertIn("degraded", data)
        self.assertIn("latencyP95Ms", data)

    def test_state_has_version_header(self) -> None:
        response = self.client.get("/api/state")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["x-seat-version"], str(response.json()["version"]))
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_config_matches_seat_count(self) -> None:
        layout = self.client.get("/api/config").json()
        state = self.client.get("/api/state").json()
        self.assertEqual(len(layout["seats"]), 48)
        self.assertEqual(state["stats"]["total"], 48)

    def test_history(self) -> None:
        data = self.client.get("/api/history", params={"limit": 5}).json()
        self.assertEqual(data["count"], len(data["items"]))
        self.assertLessEqual(data["count"], 5)
        if data["items"]:
            versions = [item["version"] for item in data["items"]]
            self.assertEqual(versions, sorted(versions))

    def test_metrics_json_and_prometheus(self) -> None:
        payload = self.client.get("/api/metrics").json()
        self.assertIn("counters", payload)
        self.assertIn("store", payload)
        self.assertIn("sse", payload)
        text = self.client.get("/api/metrics", params={"format": "prometheus"}).text
        self.assertIn("seat_publish_total", text)

    def test_source_endpoint(self) -> None:
        data = self.client.get("/api/source").json()
        self.assertEqual(data["source"], "mock")
        self.assertTrue(data["detail"]["simulated"])

    def test_unknown_route_404(self) -> None:
        self.assertEqual(self.client.get("/api/nope").status_code, 404)

    def test_healthz(self) -> None:
        data = self.client.get("/healthz").json()
        self.assertIn(data["status"], ("ok", "degraded"))

    def test_metrics_has_config_snapshot(self) -> None:
        payload = self.client.get("/api/metrics").json()
        self.assertEqual(payload["config"]["source"], "mock")
        self.assertIn("historySize", payload["store"])

    def test_metrics_config_masks_video_source_credentials(self) -> None:
        """/api/metrics 会回放整张配置表，RTSP 密码不能跟着出去（PR #7 第 1 条）。"""
        from backend.app.config import settings as app_settings

        original = app_settings.video_source
        app_settings.video_source = "rtsp://admin:s3cret@10.0.0.2/live"
        try:
            response = self.client.get("/api/metrics")
        finally:
            app_settings.video_source = original
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("s3cret", response.text)
        self.assertEqual(
            response.json()["config"]["video_source"], "rtsp://***@10.0.0.2/live"
        )

    def test_root_serves_frontend(self) -> None:
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/html", response.headers["content-type"])


# SSE 的 HTTP 行为放到 test_server.py：starlette 的 TestClient 会把响应体
# 整个读完才返回，无限推送的 SSE 在它里面必然挂住。


if __name__ == "__main__":
    unittest.main()
