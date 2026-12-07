"""真实服务测试：起一个 uvicorn，验证 SSE 推送与断线补发。

为什么单独一个文件：starlette 的 ``TestClient`` 会把响应体读完整才返回，
无限推送的 SSE 在它里面必然挂死；这里用真端口 + httpx 流式读，测的也是
答辩现场真正会跑的那条路（uvicorn + asyncio + 心跳）。

没装 uvicorn/httpx 时整组跳过。
"""

from __future__ import annotations

import asyncio
import socket
import threading
import time
import unittest

try:  # pragma: no cover - 依赖探测
    import httpx
    import uvicorn

    from backend.app.main import create_app

    HAS_SERVER = True
except Exception:  # noqa: BLE001
    HAS_SERVER = False


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@unittest.skipUnless(HAS_SERVER, "uvicorn/httpx 未安装")
class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from backend.app import config

        cls._saved = (config.settings.source, config.settings.sse_heartbeat)
        config.settings.source = "mock"
        config.settings.sse_heartbeat = 0.2

        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.server = uvicorn.Server(
            uvicorn.Config(
                create_app(),
                host="127.0.0.1",
                port=cls.port,
                log_level="warning",
                lifespan="on",
            )
        )
        cls.thread = threading.Thread(target=cls.server.run, name="test-uvicorn", daemon=True)
        cls.thread.start()
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                if httpx.get(f"{cls.base}/healthz", timeout=0.5).status_code == 200:
                    break
            except Exception:  # noqa: BLE001
                time.sleep(0.05)
        else:  # pragma: no cover - 启动失败
            raise RuntimeError("uvicorn did not start")

    @classmethod
    def tearDownClass(cls) -> None:
        from backend.app import config

        cls.server.should_exit = True
        cls.thread.join(timeout=10)
        config.settings.source, config.settings.sse_heartbeat = cls._saved

    def test_health_over_http(self) -> None:
        data = httpx.get(f"{self.base}/api/health", timeout=5).json()
        self.assertEqual(data["source"], "mock")
        self.assertEqual(data["seats"], 48)

    def test_sse_pushes_states(self) -> None:
        events: list[str] = []
        deadline = time.time() + 10
        with httpx.stream("GET", f"{self.base}/api/stream", timeout=10) as response:
            self.assertEqual(response.status_code, 200)
            self.assertIn("text/event-stream", response.headers["content-type"])
            buffer = []
            for line in response.iter_lines():
                if time.time() > deadline:  # pragma: no cover - 兜底
                    break
                buffer.append(line)
                if line.startswith("data:"):
                    events.append(line)
                if len(events) >= 1:
                    break
        self.assertTrue(any(line.startswith("retry:") for line in buffer), buffer)
        self.assertTrue(events, buffer)

    def test_sse_replay_with_last_event_id(self) -> None:
        # 先取当前版本
        version = int(httpx.get(f"{self.base}/api/state", timeout=5).headers["x-seat-version"])
        headers = {"Last-Event-ID": str(max(0, version - 2))}
        ids: list[int] = []
        deadline = time.time() + 10
        with httpx.stream("GET", f"{self.base}/api/stream", headers=headers, timeout=10) as response:
            for line in response.iter_lines():
                if line.startswith("id: "):
                    ids.append(int(line[4:]))
                if len(ids) >= 2 or time.time() > deadline:
                    break
        self.assertTrue(ids, "断线补发没有收到任何事件")
        self.assertGreaterEqual(ids[0], 1)

    def test_metrics_prometheus_over_http(self) -> None:
        text = httpx.get(f"{self.base}/metrics", timeout=5).text
        self.assertIn("seat_publish_total", text)


@unittest.skipUnless(HAS_SERVER, "uvicorn/httpx 未安装")
class StreamSessionAgainstRealStoreTests(unittest.TestCase):
    """不经过 HTTP，直接跑一遍"订阅 → 发布 → 收到"的最小闭环。"""

    def test_publish_reaches_subscriber(self) -> None:
        from backend.app.sse import StreamSession
        from backend.app.store import StateStore
        from backend.tests.helpers import make_snapshot

        store = StateStore(history=5, queue_size=4)

        async def scenario() -> str:
            store.publish(make_snapshot())
            async with StreamSession(store, heartbeat=1.0, replay_max=0) as session:
                stream = session.events()
                await stream.__anext__()  # retry
                store.publish(make_snapshot())
                chunk = await asyncio.wait_for(stream.__anext__(), timeout=2.0)
                await stream.aclose()
            return chunk

        chunk = asyncio.run(scenario())
        self.assertIn("event: state", chunk)


if __name__ == "__main__":
    unittest.main()
