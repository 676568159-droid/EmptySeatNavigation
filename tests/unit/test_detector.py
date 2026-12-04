"""检测器：坐标换算、MockDetector 可复现、YOLO 缺依赖提示。"""

from __future__ import annotations

import pytest

from vision.detector import Detection, MockDetector, YoloDetector


def test_detection_foot_and_center():
    d = Detection(x1=10.0, y1=20.0, x2=30.0, y2=100.0)
    assert d.foot == (20.0, 100.0)
    assert d.center == (20.0, 60.0)


def test_mock_detector_returns_people(layout):
    detector = MockDetector(layout, count=4, seed=7)
    detections = detector.detect(None)

    assert len(detections) == 4
    for d in detections:
        assert d.x1 < d.x2
        assert d.y1 < d.y2
        assert d.score > 0
        assert d.label == "person"


def test_mock_detector_is_deterministic(layout):
    first = MockDetector(layout, count=4, seed=11).detect(None)
    second = MockDetector(layout, count=4, seed=11).detect(None)
    assert [(d.x1, d.y1, d.x2, d.y2) for d in first] == [
        (d.x1, d.y1, d.x2, d.y2) for d in second
    ]


def test_mock_detector_caps_count(layout):
    # 4 个座位时，最多生成 max(6, 座位数) 个 agent
    assert len(MockDetector(layout, count=100, seed=1).detect(None)) == 6


def test_yolo_detector_without_ultralytics_raises():
    try:
        import ultralytics  # noqa: F401
    except ImportError:
        with pytest.raises(RuntimeError, match="ultralytics"):
            YoloDetector()
    else:
        pytest.skip("ultralytics 已安装，跳过缺依赖分支")
