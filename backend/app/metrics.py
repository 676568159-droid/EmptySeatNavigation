"""轻量指标：计数器 + 瞬时值 + 滑动窗口分位数。

只为「后端服务」自证健康：发布频率、SSE 连接与丢帧、端到端延迟、
视觉看门狗重启次数。不引入 prometheus_client，避免给学生机加依赖；
``/api/metrics?format=prometheus`` 直接吐文本，够 Grafana Agent 抓。

全部线程安全：发布会发生在事件循环线程，视觉线程里的统计由看门狗写入。
"""

from __future__ import annotations

import threading
import time
from collections import deque

from .config import settings


def _percentile(sorted_values: list[float], q: float) -> float:
    """线性插值分位数（q 取 0~1）。空列表由调用方保证不进来。"""
    if not sorted_values:
        raise ValueError("empty sample")
    if len(sorted_values) == 1:
        return sorted_values[0]
    pos = (len(sorted_values) - 1) * q
    low = int(pos)
    high = min(low + 1, len(sorted_values) - 1)
    frac = pos - low
    return sorted_values[low] * (1.0 - frac) + sorted_values[high] * frac


class RollingWindow:
    """按时间窗口保留样本，窗口外的自动丢弃。"""

    def __init__(self, window_s: float, maxlen: int = 20000) -> None:
        if window_s <= 0:
            raise ValueError("window_s must be positive")
        self.window_s = float(window_s)
        self._samples: deque[tuple[float, float]] = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def add(self, value: float, ts: float | None = None) -> None:
        now = time.time() if ts is None else float(ts)
        with self._lock:
            self._samples.append((now, float(value)))
            self._trim(now)

    def _trim(self, now: float) -> None:
        cutoff = now - self.window_s
        while self._samples and self._samples[0][0] < cutoff:
            self._samples.popleft()

    def values(self) -> list[float]:
        now = time.time()
        with self._lock:
            self._trim(now)
            return [value for _, value in self._samples]

    def summary(self) -> dict:
        values = sorted(self.values())
        if not values:
            return {"count": 0, "min": None, "p50": None, "p95": None,
                    "max": None, "mean": None}
        total = sum(values)
        return {
            "count": len(values),
            "min": round(values[0], 3),
            "p50": round(_percentile(values, 0.50), 3),
            "p95": round(_percentile(values, 0.95), 3),
            "max": round(values[-1], 3),
            "mean": round(total / len(values), 3),
        }


class Metrics:
    def __init__(self, window_s: float | None = None) -> None:
        self._lock = threading.Lock()
        self._counters: dict[str, float] = {}
        self._gauges: dict[str, float] = {}
        self._windows: dict[str, RollingWindow] = {}
        self._window_s = float(window_s if window_s is not None else settings.metrics_window)
        self.started_at = time.time()

    # -- 组装时分位窗口可以按需创建 ---------------------------------
    def set_window(self, window_s: float) -> None:
        with self._lock:
            self._window_s = float(window_s)
            self._windows.clear()

    def window(self, name: str) -> RollingWindow:
        with self._lock:
            win = self._windows.get(name)
            if win is None:
                win = RollingWindow(self._window_s)
                self._windows[name] = win
            return win

    # -- 写入 ---------------------------------------------------------
    def inc(self, name: str, n: float = 1.0) -> None:
        with self._lock:
            self._counters[name] = self._counters.get(name, 0.0) + float(n)

    def gauge(self, name: str, value: float) -> None:
        with self._lock:
            self._gauges[name] = float(value)

    def observe(self, name: str, value: float) -> None:
        self.window(name).add(value)

    # -- 读取 ---------------------------------------------------------
    def counter(self, name: str) -> float:
        with self._lock:
            return self._counters.get(name, 0.0)

    def gauge_value(self, name: str) -> float | None:
        with self._lock:
            return self._gauges.get(name)

    def snapshot(self) -> dict:
        with self._lock:
            counters = dict(self._counters)
            gauges = dict(self._gauges)
            windows = dict(self._windows)
        return {
            "uptime": round(time.time() - self.started_at, 1),
            "windowSeconds": self._window_s,
            "counters": {key: round(value, 3) for key, value in sorted(counters.items())},
            "gauges": {key: round(value, 3) for key, value in sorted(gauges.items())},
            "windows": {name: win.summary() for name, win in sorted(windows.items())},
        }

    def prometheus(self) -> str:
        """Prometheus 文本格式（无 histogram，分位数用 summary 近似）。"""
        data = self.snapshot()
        lines: list[str] = []
        for name, value in data["counters"].items():
            lines.append(f"# TYPE seat_{name} counter")
            lines.append(f"seat_{name} {value}")
        for name, value in data["gauges"].items():
            lines.append(f"# TYPE seat_{name} gauge")
            lines.append(f"seat_{name} {value}")
        for name, stats in data["windows"].items():
            for quantile, key in (("0.5", "p50"), ("0.95", "p95")):
                value = stats.get(key)
                if value is not None:
                    lines.append(f"seat_{name} {{quantile=\"{quantile}\"}} {value}")
            if stats.get("count"):
                lines.append(f"seat_{name}_count {stats['count']}")
        return "\n".join(lines) + "\n"

    def reset(self) -> None:
        with self._lock:
            self._counters.clear()
            self._gauges.clear()
            self._windows.clear()
            self.started_at = time.time()


metrics = Metrics()
