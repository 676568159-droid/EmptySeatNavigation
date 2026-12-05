"""SSE 会话测试：事件格式、心跳、断线补发、连接数上限。"""

from __future__ import annotations

import asyncio
import json
import unittest

from backend.app.sse import ClientLimiter, StreamSession, format_event, parse_last_event_id
from backend.app.store import StateStore
from backend.tests.helpers import make_snapshot


def parse_chunk(chunk: str) -> dict:
    """把一条 SSE 消息解析成 {field: value}，::: 注释行返回 {"comment": ...}。"""
    data: dict[str, str] = {}
    for line in chunk.splitlines():
        if not line:
            continue
        if line.startswith(":"):
            data["comment"] = line[1:].strip()
            continue
        field, _, value = line.partition(":")
        data[field] = value.lstrip()
    return data


class FormatTests(unittest.TestCase):
    def test_format_event_has_id_and_json_payload(self) -> None:
        snapshot = make_snapshot()
        snapshot["version"] = 7
        chunk = format_event(snapshot)
        parsed = parse_chunk(chunk)
        self.assertEqual(parsed["id"], "7")
        self.assertEqual(parsed["event"], "state")
        payload = json.loads(parsed["data"])
        self.assertEqual(payload["version"], 7)
        self.assertEqual(payload["cameraId"], "test-01")

    def test_parse_last_event_id(self) -> None:
        self.assertEqual(parse_last_event_id("42"), 42)
        self.assertEqual(parse_last_event_id(" 7 "), 7)
        self.assertIsNone(parse_last_event_id(None))
        self.assertIsNone(parse_last_event_id("abc"))
        self.assertIsNone(parse_last_event_id("-1"))


class LimiterTests(unittest.TestCase):
    def test_limits_and_counts_rejections(self) -> None:
        limiter = ClientLimiter(limit=2)
        self.assertTrue(limiter.acquire())
        self.assertTrue(limiter.acquire())
        self.assertFalse(limiter.acquire())
        self.assertEqual(limiter.active, 2)
        self.assertEqual(limiter.status()["rejected"], 1)
        limiter.release()
        self.assertTrue(limiter.acquire())
        self.assertEqual(limiter.active, 2)


class SessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = StateStore(history=10, queue_size=4)

    def test_retry_then_live_publish(self) -> None:
        async def scenario() -> list[dict]:
            self.store.publish(make_snapshot())
            async with StreamSession(self.store, heartbeat=1.0, replay_max=0) as session:
                stream = session.events()
                chunks = []
                retry = await stream.__anext__()
                self.assertIn("retry", retry)
                # 连上就先给当前快照，不让新页面干等一个发布周期
                immediate = parse_chunk(await asyncio.wait_for(stream.__anext__(), timeout=2.0))
                self.store.publish(make_snapshot())
                live = await asyncio.wait_for(stream.__anext__(), timeout=2.0)
                chunks.extend([immediate, parse_chunk(live)])
                await stream.aclose()
            return chunks

        chunks = asyncio.run(scenario())
        self.assertEqual([chunk["id"] for chunk in chunks], ["1", "2"])
        self.assertEqual(json.loads(chunks[1]["data"])["version"], 2)

    def test_replay_after_last_event_id(self) -> None:
        async def scenario() -> list[dict]:
            for _ in range(3):
                self.store.publish(make_snapshot())
            async with StreamSession(
                self.store, last_event_id=1, heartbeat=1.0, replay_max=10
            ) as session:
                stream = session.events()
                await stream.__anext__()  # retry
                first = parse_chunk(await stream.__anext__())
                second = parse_chunk(await stream.__anext__())
                await stream.aclose()
            return [first, second]

        chunks = asyncio.run(scenario())
        self.assertEqual([chunk["id"] for chunk in chunks], ["2", "3"])
        self.assertEqual([json.loads(chunk["data"])["version"] for chunk in chunks], [2, 3])

    def test_replay_respects_max(self) -> None:
        async def scenario() -> int:
            for _ in range(5):
                self.store.publish(make_snapshot())
            async with StreamSession(
                self.store, last_event_id=1, heartbeat=1.0, replay_max=2
            ) as session:
                stream = session.events()
                await stream.__anext__()
                await stream.__anext__()
                await stream.__anext__()
                await stream.aclose()
            return session.replayed

        self.assertEqual(asyncio.run(scenario()), 2)

    def test_heartbeat_when_idle(self) -> None:
        async def scenario() -> dict:
            self.store.publish(make_snapshot())
            async with StreamSession(self.store, heartbeat=0.05, replay_max=0) as session:
                stream = session.events()
                await stream.__anext__()  # retry
                # 先收掉订阅后立刻到达的第一帧，然后进入空闲等心跳
                while True:
                    chunk = await asyncio.wait_for(stream.__anext__(), timeout=2.0)
                    parsed = parse_chunk(chunk)
                    if "comment" in parsed:
                        await stream.aclose()
                        return parsed

        parsed = asyncio.run(scenario())
        self.assertTrue(parsed["comment"].startswith("ping"))

    def test_unsubscribe_after_session(self) -> None:
        async def scenario() -> int:
            async with StreamSession(self.store, heartbeat=0.2):
                self.assertEqual(self.store.subscriber_count, 1)
            return self.store.subscriber_count

        self.assertEqual(asyncio.run(scenario()), 0)

    def test_events_require_context(self) -> None:
        session = StreamSession(self.store)

        async def scenario() -> None:
            with self.assertRaises(RuntimeError):
                await session.events().__anext__()

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
