"""端到端延迟探针：订阅 SSE，统计"画面时刻 → 浏览器收到"的延迟分布。

答辩用的那个数字就来自这里，不要凭感觉写"延迟很低"。

用法（项目根目录，服务已启动）::

    python -m backend.tools.latency_probe --url http://127.0.0.1:8000 --seconds 30
    python -m backend.tools.latency_probe --seconds 10 --json

指标说明：

- ``e2e_ms`` = 客户端收到事件的时刻 − 快照 ``ts``（视觉/模拟器打的时间戳）。
  注意这里面包含视觉侧 1/fps 的采样间隔，所以它天然 >= 1/fps。
- ``interarrival_ms`` = 相邻两条推送之间的间隔，用来判断发布循环有没有卡。
- 服务器自己的发布延迟（不含网络）看 ``/api/metrics`` 的 ``publish_latency_ms``。

依赖 ``httpx``（见 backend/requirements-dev.txt）。
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from collections import deque

try:
    import httpx
except ImportError:  # pragma: no cover
    raise SystemExit("需要 httpx：pip install -r backend/requirements-dev.txt")


def percentile(values: list[float], q: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q
    low = int(pos)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] * (1 - (pos - low)) + ordered[high] * (pos - low)


def summarize(values: list[float]) -> dict:
    if not values:
        return {"count": 0}
    return {
        "count": len(values),
        "min": round(min(values), 1),
        "p50": round(percentile(values, 0.50), 1),
        "p95": round(percentile(values, 0.95), 1),
        "max": round(max(values), 1),
        "mean": round(statistics.fmean(values), 1),
    }


def run(url: str, seconds: float, *, verbose: bool = False) -> dict:
    base = url.rstrip("/")
    e2e: list[float] = []
    intervals: list[float] = []
    versions: deque[int] = deque(maxlen=2)
    started = time.time()
    last_received: float | None = None
    heartbeat_count = 0

    with httpx.Client(timeout=httpx.Timeout(seconds + 10.0)) as client:
        with client.stream("GET", f"{base}/api/stream") as response:
            response.raise_for_status()
            for line in response.iter_lines():
                now = time.time()
                if now - started >= seconds:
                    break
                if line.startswith(":"):  # ": ping <ts>"
                    heartbeat_count += 1
                    continue
                if not line.startswith("data: "):
                    continue
                payload = json.loads(line[6:])
                snapshot_ts = float(payload.get("ts") or 0.0)
                if snapshot_ts <= 0:
                    continue
                e2e.append((now - snapshot_ts) * 1000.0)
                if last_received is not None:
                    intervals.append((now - last_received) * 1000.0)
                last_received = now
                versions.append(int(payload.get("version", 0)))
                if verbose:
                    print(
                        f"v={payload.get('version')} ts_age_ms={e2e[-1]:.1f} "
                        f"occupied={payload.get('stats', {}).get('occupied')}",
                        flush=True,
                    )

    health = {}
    try:
        health = httpx.get(f"{base}/api/health", timeout=5).json()
    except Exception:  # noqa: BLE001
        pass

    return {
        "url": base,
        "seconds": seconds,
        "events": len(e2e),
        "heartbeats": heartbeat_count,
        "e2e_ms": summarize(e2e),
        "interarrival_ms": summarize(intervals),
        "versions": list(versions),
        "server": {
            "source": health.get("source"),
            "degraded": health.get("degraded"),
            "latencyP95Ms": health.get("latencyP95Ms"),
            "version": health.get("version"),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="测量 /api/stream 的端到端延迟")
    parser.add_argument("--url", default="http://127.0.0.1:8000", help="服务地址")
    parser.add_argument("--seconds", type=float, default=15.0, help="采样时长")
    parser.add_argument("--json", action="store_true", help="只输出 JSON")
    parser.add_argument("-v", "--verbose", action="store_true", help="逐条打印")
    args = parser.parse_args(argv)

    result = run(args.url, args.seconds, verbose=args.verbose)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if not result["events"]:
        print("没有收到任何状态事件：检查 SEAT_SOURCE 与 /api/health")
        return 1

    print(f"采样 {result['seconds']}s，收到 {result['events']} 条状态（心跳 {result['heartbeats']} 次）")
    e2e = result["e2e_ms"]
    print(
        f"端到端延迟 ms：p50={e2e['p50']} p95={e2e['p95']} max={e2e['max']} "
        f"(n={e2e['count']})"
    )
    gap = result["interarrival_ms"]
    if gap.get("count"):
        print(f"推送间隔 ms：p50={gap['p50']} p95={gap['p95']} max={gap['max']}")
    server = result["server"]
    print(f"服务端：source={server['source']} degraded={server['degraded']} "
          f"server_p95={server['latencyP95Ms']}ms v={server['version']}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
