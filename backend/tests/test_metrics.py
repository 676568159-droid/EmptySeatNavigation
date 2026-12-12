"""指标测试：计数器、滑动窗口分位数、Prometheus 输出。"""

from __future__ import annotations

import time
import unittest

from backend.app.metrics import Metrics, RollingWindow


class RollingWindowTests(unittest.TestCase):
    def test_percentiles(self) -> None:
        window = RollingWindow(window_s=60.0)
        for value in (10.0, 20.0, 30.0, 40.0):
            window.add(value)
        summary = window.summary()
        self.assertEqual(summary["count"], 4)
        self.assertEqual(summary["min"], 10.0)
        self.assertEqual(summary["max"], 40.0)
        self.assertAlmostEqual(summary["p50"], 25.0, places=3)
        self.assertGreater(summary["p95"], 38.0)

    def test_old_samples_expire(self) -> None:
        window = RollingWindow(window_s=1.0)
        now = time.time()
        window.add(100.0, ts=now - 10.0)
        window.add(5.0, ts=now)
        summary = window.summary()
        self.assertEqual(summary["count"], 1)
        self.assertEqual(summary["max"], 5.0)

    def test_empty_summary(self) -> None:
        summary = RollingWindow(window_s=1.0).summary()
        self.assertEqual(summary["count"], 0)
        self.assertIsNone(summary["p95"])

    def test_invalid_window_rejected(self) -> None:
        with self.assertRaises(ValueError):
            RollingWindow(window_s=0)


class MetricsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.metrics = Metrics(window_s=60.0)

    def test_counters_and_gauges(self) -> None:
        self.metrics.inc("publish_total")
        self.metrics.inc("publish_total", 2)
        self.metrics.gauge("sse_clients", 3)
        snapshot = self.metrics.snapshot()
        self.assertEqual(snapshot["counters"]["publish_total"], 3)
        self.assertEqual(snapshot["gauges"]["sse_clients"], 3)
        self.assertEqual(self.metrics.counter("publish_total"), 3)
        self.assertEqual(self.metrics.gauge_value("sse_clients"), 3)

    def test_observe_creates_window(self) -> None:
        self.metrics.observe("latency_ms", 12.0)
        self.metrics.observe("latency_ms", 30.0)
        summary = self.metrics.snapshot()["windows"]["latency_ms"]
        self.assertEqual(summary["count"], 2)
        self.assertEqual(summary["max"], 30.0)

    def test_prometheus_output(self) -> None:
        self.metrics.inc("publish_total", 5)
        self.metrics.gauge("sse_clients", 2)
        self.metrics.observe("latency_ms", 10.0)
        text = self.metrics.prometheus()
        self.assertIn("seat_publish_total 5", text)
        self.assertIn("seat_sse_clients 2", text)
        self.assertIn('seat_latency_ms {quantile="0.5"}', text)

    def test_reset(self) -> None:
        self.metrics.inc("a")
        self.metrics.reset()
        self.assertEqual(self.metrics.snapshot()["counters"], {})


if __name__ == "__main__":
    unittest.main()
