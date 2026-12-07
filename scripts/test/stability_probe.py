"""稳定性探针：起一个真实 uvicorn，周期采样内存、版本、发布计数与 SSE 抽检。

对应 `docs/test-plan.md` 的 PF-03（连续运行 30 分钟，内存无持续增长）。
默认跑 30 分钟；现场没时间时可用 ``--seconds 60`` 先做冒烟。

用法（项目根目录）::

    python scripts/test/stability_probe.py --seconds 1800
    python scripts/test/stability_probe.py --seconds 60 --json-out /tmp/stability.json

退出码：0 = 全部检查通过；1 = 版本回退、SSE 抽检失败或出现意外 degraded。
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

try:
    import httpx
except ImportError:  # pragma: no cover
    raise SystemExit("需要 httpx：pip install -r tests/requirements-dev.txt")

ROOT = Path(__file__).resolve().parents[2]


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def rss_kb(pid: int) -> int | None:
    try:
        for line in Path(f"/proc/{pid}/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except OSError:  # pragma: no cover - 非 Linux 或进程已退出
        return None
    return None


def wait_ready(base: str, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if httpx.get(base + "/api/health", timeout=1.0).status_code == 200:
                return
        except Exception:  # noqa: BLE001
            time.sleep(0.2)
    raise RuntimeError("uvicorn did not become ready")


def sse_probe(base: str, last_event_id: int | None = None, timeout: float = 10.0) -> dict:
    """连一次 SSE，读到第一条 state 事件就断开；可带 Last-Event-ID 验证补发。"""
    headers = {}
    if last_event_id is not None:
        headers["Last-Event-ID"] = str(last_event_id)
    started = time.time()
    event_id: int | None = None
    payload: dict | None = None
    with httpx.Client(timeout=httpx.Timeout(timeout)) as client:
        with client.stream("GET", base + "/api/stream", headers=headers) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if line.startswith("id: "):
                    event_id = int(line[4:])
                elif line.startswith("data: "):
                    payload = json.loads(line[6:])
                    break
                if time.time() - started > timeout:
                    break
    if payload is None:
        raise RuntimeError("no state event within %.0fs" % timeout)
    snapshot_ts = float(payload.get("ts") or 0.0)
    return {
        "version": int(payload.get("version", 0)),
        "id": event_id,
        "e2eMs": round((time.time() - snapshot_ts) * 1000.0, 1) if snapshot_ts else None,
    }


def summarize(samples: list[dict], failures: list[str], elapsed: float, args) -> dict:
    rss = [item["rssKb"] for item in samples if item.get("rssKb")]
    versions = [item["version"] for item in samples]
    publish = [item["publishTotal"] for item in samples]
    sse = [item["sse"] for item in samples if item.get("sse")]
    reconnect = [item["reconnect"] for item in samples if item.get("reconnect")]
    return {
        "seconds": round(elapsed, 1),
        "samples": len(samples),
        "source": args.source,
        "pushInterval": args.push_interval,
        "rssKb": {
            "first": rss[0] if rss else None,
            "last": rss[-1] if rss else None,
            "min": min(rss) if rss else None,
            "max": max(rss) if rss else None,
            "delta": (rss[-1] - rss[0]) if len(rss) >= 2 else None,
            "perMinute": (
                round((rss[-1] - rss[0]) / max(elapsed / 60.0, 1e-6), 1)
                if len(rss) >= 2
                else None
            ),
        },
        "version": {
            "first": versions[0] if versions else None,
            "last": versions[-1] if versions else None,
            "monotonic": all(b >= a for a, b in zip(versions, versions[1:])),
        },
        "publishTotal": {
            "first": publish[0] if publish else None,
            "last": publish[-1] if publish else None,
            "delta": (publish[-1] - publish[0]) if len(publish) >= 2 else None,
        },
        "degradedSamples": sum(1 for item in samples if item.get("degraded")),
        "sseProbes": len(sse),
        "sseFailures": sum(1 for item in sse if not item.get("ok")),
        "reconnectProbes": len(reconnect),
        "reconnectFailures": sum(1 for item in reconnect if not item.get("ok")),
        "latencyP95MsMax": max(
            (item["latencyP95Ms"] for item in samples if item.get("latencyP95Ms")),
            default=None,
        ),
        "failures": failures[:20],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="长跑稳定性探针（默认 30 分钟）")
    parser.add_argument("--seconds", type=float, default=1800.0, help="跑多久")
    parser.add_argument("--interval", type=float, default=10.0, help="采样间隔（秒）")
    parser.add_argument("--sse-every", type=float, default=60.0, help="SSE 抽检间隔（秒）")
    parser.add_argument("--source", default="mock", help="SEAT_SOURCE")
    parser.add_argument("--push-interval", type=float, default=0.5, help="PUSH_INTERVAL")
    parser.add_argument("--port", type=int, default=0, help="服务端口，0 表示自动选择")
    parser.add_argument("--json-out", help="把结果另存为 JSON")
    args = parser.parse_args(argv)

    port = args.port or free_port()
    base = "http://127.0.0.1:" + str(port)
    env = os.environ.copy()
    env.update(
        {
            "SEAT_SOURCE": args.source,
            "PUSH_INTERVAL": str(args.push_interval),
            "LOG_LEVEL": "WARNING",
        }
    )
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "backend.app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    samples: list[dict] = []
    failures: list[str] = []
    started = time.time()
    next_sse = started
    last_version: int | None = None
    try:
        wait_ready(base)
        while time.time() - started < args.seconds:
            now = time.time()
            health = httpx.get(base + "/api/health", timeout=5.0).json()
            metrics = httpx.get(base + "/api/metrics", timeout=5.0).json()
            version = int(health.get("version") or 0)
            if last_version is not None and version < last_version:
                failures.append(f"version regressed: {last_version} -> {version}")
            last_version = version
            if health.get("degraded"):
                failures.append(f"unexpected degraded at t={now - started:.0f}s")

            sample = {
                "t": round(now - started, 1),
                "rssKb": rss_kb(proc.pid),
                "version": version,
                "degraded": bool(health.get("degraded")),
                "clients": health.get("clients"),
                "historySize": health.get("historySize"),
                "latencyP95Ms": health.get("latencyP95Ms"),
                "publishTotal": metrics.get("store", {}).get("publishCount"),
            }

            if now >= next_sse:
                next_sse = now + args.sse_every
                try:
                    probe = sse_probe(base)
                    sample["sse"] = {"ok": True, **probe}
                    try:
                        reconnect = sse_probe(base, last_event_id=max(0, probe["version"] - 3))
                        sample["reconnect"] = {"ok": True, **reconnect}
                    except Exception as exc:  # noqa: BLE001
                        sample["reconnect"] = {"ok": False, "error": repr(exc)}
                        failures.append(f"reconnect probe failed: {exc!r}")
                except Exception as exc:  # noqa: BLE001
                    sample["sse"] = {"ok": False, "error": repr(exc)}
                    failures.append(f"sse probe failed: {exc!r}")

            samples.append(sample)
            print(
                f"t={sample['t']:6.1f}s rss={sample['rssKb']}kB v={version} "
                f"publish={sample['publishTotal']} degraded={sample['degraded']}",
                flush=True,
            )
            time.sleep(max(0.0, args.interval - (time.time() - now)))
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover
            proc.kill()
            proc.wait(timeout=5)

    result = summarize(samples, failures, time.time() - started, args)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text)
    if args.json_out:
        Path(args.json_out).write_text(text + "\n", encoding="utf-8")

    ok = (
        bool(samples)
        and result["version"]["monotonic"]
        and result["sseFailures"] == 0
        and result["reconnectFailures"] == 0
        and result["degradedSamples"] == 0
        and not failures
    )
    return 0 if ok else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
