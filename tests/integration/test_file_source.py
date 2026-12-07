"""file 数据源集成测试：合法状态更新、坏文件不拖垮服务。"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from backend.app.snapshot import build_snapshot


def _write_state(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    stamp = time.time() + 1.0
    os.utime(path, (stamp, stamp))


def test_file_source_updates_state(file_client, layout, wait_until):
    client, state_file = file_client

    # 文件不存在时服务仍可用，只是保持初始空快照
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/health").json()["source"] == "file"

    snapshot = build_snapshot(
        layout,
        {"A1": {"occupied": True, "confidence": 0.91, "since": 100.0, "personId": 3}},
        ts=101.0,
        source="vision",
    )
    _write_state(state_file, snapshot)

    def a1_occupied() -> bool:
        state = client.get("/api/state").json()
        seats = {seat["id"]: seat for seat in state["seats"]}
        return seats["A1"]["occupied"]

    assert wait_until(a1_occupied, timeout=2.0)
    state = client.get("/api/state").json()
    assert state["source"] == "vision"
    assert state["stats"]["occupied"] == 1


def test_malformed_state_file_keeps_last_snapshot(file_client, layout, wait_until):
    client, state_file = file_client

    snapshot = build_snapshot(
        layout,
        {"A1": {"occupied": True, "confidence": 0.9, "since": 100.0, "personId": 1}},
        ts=101.0,
        source="vision",
    )
    _write_state(state_file, snapshot)
    assert wait_until(
        lambda: {s["id"]: s for s in client.get("/api/state").json()["seats"]}["A1"][
            "occupied"
        ],
        timeout=2.0,
    )
    last_version = client.get("/api/state").json()["version"]

    # 写入坏 JSON，服务应继续可用，并保留上一个快照
    state_file.write_text("{broken-json", encoding="utf-8")
    time.sleep(0.2)

    assert client.get("/api/health").status_code == 200
    state = client.get("/api/state").json()
    assert state["version"] >= last_version
    assert {s["id"]: s for s in state["seats"]}["A1"]["occupied"] is True
