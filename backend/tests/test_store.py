"""状态仓库测试：版本号、历史、订阅者背压。"""

from __future__ import annotations

import asyncio
import threading
import unittest

from backend.app.store import StateStore
from backend.tests.helpers import make_snapshot


class VersionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = StateStore(history=3, queue_size=2)

    def test_version_starts_at_one_and_is_monotonic(self) -> None:
        self.assertEqual(self.store.version, 0)
        first = self.store.publish(make_snapshot())
        second = self.store.publish(make_snapshot())
        self.assertEqual(first["version"], 1)
        self.assertEqual(second["version"], 2)
        self.assertEqual(self.store.version, 2)

    def test_get_returns_a_copy(self) -> None:
        self.store.publish(make_snapshot())
        snapshot = self.store.get()
        snapshot["seats"] = []
        self.assertEqual(len(self.store.get()["seats"]), 3)

    def test_publish_keeps_caller_payload_untouched(self) -> None:
        payload = make_snapshot()
        self.store.publish(payload)
        self.assertNotIn("version", payload)

    def test_stats_counters(self) -> None:
        self.store.publish(make_snapshot())
        self.store.skip()
        stats = self.store.stats()
        self.assertEqual(stats["publishCount"], 1)
        self.assertEqual(stats["skippedCount"], 1)
        self.assertEqual(stats["version"], 1)
        self.assertIsNotNone(stats["lastPublishAgeMs"])


class HistoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = StateStore(history=4)

    def test_history_is_capped(self) -> None:
        for _ in range(10):
            self.store.publish(make_snapshot())
        items = self.store.history()
        self.assertEqual(len(items), 4)
        self.assertEqual([item["version"] for item in items], [7, 8, 9, 10])

    def test_history_since_and_limit(self) -> None:
        for _ in range(5):
            self.store.publish(make_snapshot())
        self.assertEqual([i["version"] for i in self.store.history(since=2)], [3, 4, 5])
        self.assertEqual([i["version"] for i in self.store.history(since=2, limit=1)], [5])
        self.assertEqual(self.store.history(since=99), [])

    def test_history_items_are_copies(self) -> None:
        self.store.publish(make_snapshot())
        item = self.store.history()[0]
        item["seats"] = []
        self.assertEqual(len(self.store.history()[0]["seats"]), 3)


class SubscriberTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = StateStore(history=10, queue_size=2)

    def test_subscriber_receives_publishes(self) -> None:
        subscriber = self.store.subscribe()
        self.store.publish(make_snapshot())
        items = subscriber.drain()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["version"], 1)
        self.assertEqual(subscriber.pending, 0)
        self.store.unsubscribe(subscriber)

    def test_slow_subscriber_coalesces(self) -> None:
        subscriber = self.store.subscribe()
        for _ in range(5):
            self.store.publish(make_snapshot())
        self.assertEqual(subscriber.pending, 2)  # 队列上限
        self.assertEqual(subscriber.dropped, 3)
        items = subscriber.drain()
        self.assertEqual([item["version"] for item in items], [4, 5])
        self.store.unsubscribe(subscriber)

    def test_unsubscribe_stops_delivery(self) -> None:
        subscriber = self.store.subscribe()
        self.store.unsubscribe(subscriber)
        self.store.publish(make_snapshot())
        self.assertEqual(subscriber.pending, 0)
        self.assertEqual(self.store.subscriber_count, 0)

    def test_publish_from_other_thread(self) -> None:
        subscriber = self.store.subscribe()

        def publish_many() -> None:
            for _ in range(3):
                self.store.publish(make_snapshot())

        thread = threading.Thread(target=publish_many)
        thread.start()
        thread.join()
        self.assertGreaterEqual(subscriber.pending, 1)
        self.store.unsubscribe(subscriber)

    def test_subscriber_wait_wakes_on_publish(self) -> None:
        async def scenario() -> bool:
            subscriber = self.store.subscribe()
            try:
                threading.Thread(target=self.store.publish, args=(make_snapshot(),)).start()
                return await subscriber.wait(timeout=1.0)
            finally:
                self.store.unsubscribe(subscriber)

        self.assertTrue(asyncio.run(scenario()))

    def test_subscriber_wait_times_out(self) -> None:
        async def scenario() -> bool:
            subscriber = self.store.subscribe()
            try:
                return await subscriber.wait(timeout=0.05)
            finally:
                self.store.unsubscribe(subscriber)

        self.assertFalse(asyncio.run(scenario()))


class ResetTests(unittest.TestCase):
    def test_reset_clears_everything(self) -> None:
        store = StateStore(history=2)
        store.subscribe()
        store.publish(make_snapshot())
        store.reset()
        self.assertEqual(store.version, 0)
        self.assertEqual(store.history(), [])
        self.assertEqual(store.subscriber_count, 0)
        self.assertEqual(store.publish_count, 0)


class SeedTests(unittest.TestCase):
    def test_seed_keeps_version_monotonic_across_restart(self) -> None:
        store = StateStore()
        store.publish(make_snapshot())
        self.assertEqual(store.version, 1)
        self.assertEqual(store.seed_version(1_700_000_000_000), 1_700_000_000_000)
        after = store.publish(make_snapshot())
        self.assertEqual(after["version"], 1_700_000_000_001)

    def test_seed_never_lowers_version(self) -> None:
        store = StateStore()
        store.publish(make_snapshot())
        store.publish(make_snapshot())
        self.assertEqual(store.seed_version(1), 2)  # 比当前小，不允许回退

    def test_constructor_seed(self) -> None:
        store = StateStore(version_seed=42)
        self.assertEqual(store.version, 42)
        self.assertEqual(store.publish(make_snapshot())["version"], 43)


if __name__ == "__main__":
    unittest.main()
