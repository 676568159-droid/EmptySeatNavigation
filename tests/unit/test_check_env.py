"""自检输出的凭据脱敏测试。"""

from __future__ import annotations

import sys

from scripts.check_env import main
from scripts.redact import mask_source


def test_mask_source_removes_credentials() -> None:
    masked = mask_source("rtsp://admin:Secret123@10.0.0.9/live")
    assert masked == "rtsp://***@10.0.0.9/live"
    assert "Secret" not in masked
    assert "admin" not in masked


def test_mask_source_keeps_values_without_credentials() -> None:
    assert mask_source(0) == "0"
    assert mask_source("data/raw/demo.mp4") == "data/raw/demo.mp4"
    assert mask_source("rtsp://10.0.0.9/live") == "rtsp://10.0.0.9/live"


def test_check_env_output_masks_video_source(monkeypatch, capsys) -> None:
    monkeypatch.setenv("VIDEO_SOURCE", "rtsp://admin:Secret123@10.0.0.9/live")
    monkeypatch.setattr(sys, "argv", ["check_env.py"])

    main()

    output = capsys.readouterr().out
    assert "Secret123" not in output
    assert "admin:" not in output
    assert "***@10.0.0.9" in output
