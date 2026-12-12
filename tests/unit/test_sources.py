"""数据源：file 读取、坏文件容错、vision 降级。"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from backend.app import sources as sources_module
from backend.app.sources import FileSource, MockSource, build_source


def _write(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    # 显式推进 mtime，避免文件系统时间精度导致的“内容没变”误判
    stamp = time.time() + 1.0
    os.utime(path, (stamp, stamp))


def test_file_source_missing_file(monkeypatch, tmp_path, settings):
    monkeypatch.setattr(settings, "state_file", tmp_path / "missing.json")
    source = FileSource({"cameraId": "cam", "seats": []})
    assert source.poll() is None


def test_file_source_reads_valid_state(monkeypatch, tmp_path, settings):
    path = tmp_path / "state.json"
    monkeypatch.setattr(settings, "state_file", path)
    _write(path, {"seats": [{"id": "A1", "occupied": True}]})

    source = FileSource({"cameraId": "cam", "seats": []})
    data = source.poll()

    assert data is not None
    assert data["cameraId"] == "cam"
    assert data["source"] == "file"
    assert data["ts"] > 0
    assert data["seats"][0]["occupied"] is True


def test_file_source_skips_unchanged_file(monkeypatch, tmp_path, settings):
    path = tmp_path / "state.json"
    monkeypatch.setattr(settings, "state_file", path)
    _write(path, {"seats": [{"id": "A1", "occupied": True}]})

    source = FileSource({"seats": []})
    assert source.poll() is not None
    assert source.poll() is None


def test_file_source_ignores_malformed_json(monkeypatch, tmp_path, settings):
    path = tmp_path / "state.json"
    monkeypatch.setattr(settings, "state_file", path)
    path.write_text("{not-json", encoding="utf-8")

    source = FileSource({"seats": []})
    assert source.poll() is None


def test_file_source_ignores_wrong_shape(monkeypatch, tmp_path, settings):
    path = tmp_path / "state.json"
    monkeypatch.setattr(settings, "state_file", path)
    _write(path, {"seats": "not-a-list"})

    source = FileSource({"seats": []})
    assert source.poll() is None


def test_build_source_mock_and_file(monkeypatch, settings):
    monkeypatch.setattr(settings, "source", "mock")
    assert isinstance(build_source({"seats": []}), MockSource)

    monkeypatch.setattr(settings, "source", "file")
    assert isinstance(build_source({"seats": []}), FileSource)


def test_build_source_falls_back_to_mock_when_vision_raises(monkeypatch, settings):
    class BrokenVision:
        def __init__(self, layout):
            raise RuntimeError("no vision deps")

    monkeypatch.setattr(settings, "source", "vision")
    monkeypatch.setattr(sources_module, "VisionSource", BrokenVision)

    assert isinstance(build_source({"seats": []}), MockSource)
