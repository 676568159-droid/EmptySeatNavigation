"""全景稳定视角抽取脚本回归测试（成员4 / 数据工程）。

覆盖：
- 重投影查找表形状、取值范围；
- 朝向中心映射到全景中心；偏航角改变中心经度；
- 底部水印条带裁剪行数；
- 非法参数报错；
- CLI 从合成全景视频抽帧，退出码与落盘校验；视频缺失非零退出。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.extract_panorama import (  # noqa: E402
    build_perspective_map,
    project_perspective,
    extract_panorama,
    main as panorama_main,
)


def _write_synthetic_video(path: str, frames: int, w: int = 640, h: int = 320,
                           fps: int = 10) -> None:
    writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), fps, (w, h))
    assert writer.isOpened(), "无法打开合成视频编码器"
    for i in range(frames):
        img = np.full((h, w, 3), (i * 8) % 255, np.uint8)
        # 加一条纵向渐变，便于确认画面确实来自全景帧
        img[:, :, 1] = np.linspace(0, 255, w, dtype=np.uint8)
        writer.write(img)
    writer.release()


def _run(argv: list[str]) -> int:
    old = sys.argv
    sys.argv = argv
    try:
        return panorama_main()
    finally:
        sys.argv = old


# ---------- 查找表 ----------


def test_map_shape_and_range() -> None:
    map_x, map_y = build_perspective_map(640, 320, 320, 180, 0.0, 0.0, 90.0)
    assert map_x.shape == (180, 320)
    assert map_y.shape == (180, 320)
    assert map_x.dtype == np.float32
    assert map_y.dtype == np.float32
    assert map_x.min() >= 0 and map_x.max() < 640
    assert map_y.min() >= 0 and map_y.max() < 320


def test_center_pixel_maps_to_panorama_center() -> None:
    pan_w, pan_h, out_w, out_h = 640, 320, 320, 180
    map_x, map_y = build_perspective_map(pan_w, pan_h, out_w, out_h, 0.0, 0.0, 90.0)
    row, col = out_h // 2, out_w // 2
    assert abs(map_x[row, col] - pan_w / 2) < 1e-3
    assert abs(map_y[row, col] - pan_h / 2) < 1e-3


def test_yaw_rotates_center_longitude() -> None:
    pan_w, pan_h, out_w, out_h = 640, 320, 320, 180
    map_x, _ = build_perspective_map(pan_w, pan_h, out_w, out_h, 90.0, 0.0, 90.0)
    row, col = out_h // 2, out_w // 2
    # yaw=90° 时中心应对到全景经度 +90°，即宽度 3/4 处
    assert abs(map_x[row, col] - pan_w * 0.75) < 1e-3


def test_pitch_positive_points_to_panorama_top() -> None:
    pan_w, pan_h, out_w, out_h = 640, 320, 320, 180
    _, map_y = build_perspective_map(pan_w, pan_h, out_w, out_h, 0.0, 30.0, 90.0)
    row, col = out_h // 2, out_w // 2
    # 抬头为正：pitch=+30° 中心应映射到全景上半部（y < pan_h/2）
    assert map_y[row, col] < pan_h / 2
    # 与 reviewer 基准一致：pan_h=320 时约 106.67
    assert abs(map_y[row, col] - pan_h * (0.5 - 30.0 / 180.0)) < 1e-3


def test_pitch_negative_points_to_panorama_bottom() -> None:
    pan_w, pan_h, out_w, out_h = 640, 320, 320, 180
    _, map_y = build_perspective_map(pan_w, pan_h, out_w, out_h, 0.0, -30.0, 90.0)
    row, col = out_h // 2, out_w // 2
    # 低头为负：pitch=-30° 中心应映射到全景下半部（y > pan_h/2）
    assert map_y[row, col] > pan_h / 2


def test_pitch_positive_and_negative_are_symmetric() -> None:
    pan_w, pan_h, out_w, out_h = 640, 320, 320, 180
    _, map_y_pos = build_perspective_map(pan_w, pan_h, out_w, out_h, 0.0, 30.0, 90.0)
    _, map_y_neg = build_perspective_map(pan_w, pan_h, out_w, out_h, 0.0, -30.0, 90.0)
    row, col = out_h // 2, out_w // 2
    # 正负等角中心关于全景中线对称
    center_pos, center_neg = map_y_pos[row, col], map_y_neg[row, col]
    assert abs((center_pos + center_neg) - pan_h) < 1e-3


def test_invalid_params_raise() -> None:
    with pytest.raises(ValueError):
        build_perspective_map(640, 320, 320, 180, 0.0, 0.0, 180.0)
    with pytest.raises(ValueError):
        build_perspective_map(0, 320, 320, 180, 0.0, 0.0, 90.0)

    frame = np.zeros((320, 640, 3), np.uint8)
    mx, my = build_perspective_map(640, 320, 320, 180, 0.0, 0.0, 90.0)
    with pytest.raises(ValueError):
        project_perspective(frame, mx, my, 1.0)


# ---------- 投影与裁剪 ----------


def test_project_output_shape_and_bottom_crop() -> None:
    pan_w, pan_h, out_w, out_h = 640, 320, 320, 180
    mx, my = build_perspective_map(pan_w, pan_h, out_w, out_h, 0.0, 0.0, 90.0)
    frame = np.full((pan_h, pan_w, 3), 120, np.uint8)

    view_full = project_perspective(frame, mx, my, 0.0)
    assert view_full.shape == (out_h, out_w, 3)

    view_crop = project_perspective(frame, mx, my, 0.1)
    assert view_crop.shape[0] == round(out_h * 0.9)
    assert view_crop.shape[1] == out_w


# ---------- CLI ----------


def test_cli_extracts_synthetic_video(tmp_path: Path) -> None:
    video = tmp_path / "pano.avi"
    out_dir = tmp_path / "frames"
    _write_synthetic_video(str(video), frames=30)

    rc = _run([
        "extract_panorama.py",
        "--video", str(video),
        "--out-dir", str(out_dir),
        "--interval", "10",
        "--out-width", "320",
        "--out-height", "180",
        "--bottom-crop", "0.1",
    ])
    assert rc == 0

    files = sorted(out_dir.glob("*.jpg"))
    assert len(files) == 3
    for f in files:
        assert f.stat().st_size > 0
        img = cv2.imread(str(f))
        assert img is not None
        assert img.shape[1] == 320
        assert img.shape[0] == round(180 * 0.9)


def test_cli_missing_video_fails(tmp_path: Path) -> None:
    rc = _run([
        "extract_panorama.py",
        "--video", str(tmp_path / "no_such.avi"),
        "--out-dir", str(tmp_path / "frames"),
    ])
    assert rc == 1


def test_extract_panorama_missing_file_returns_failure(tmp_path: Path) -> None:
    saved, failed = extract_panorama(str(tmp_path / "nope.avi"), str(tmp_path / "out"))
    assert saved == 0
    assert failed == 1
