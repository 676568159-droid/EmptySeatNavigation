"""配置测试：环境变量解析、非法值回退、启动描述。"""

from __future__ import annotations

import json
import unittest

from backend.app.config import Settings


class DefaultTests(unittest.TestCase):
    def test_defaults(self) -> None:
        settings = Settings(env={})
        self.assertEqual(settings.source, "mock")
        self.assertEqual(settings.push_interval, 0.5)
        self.assertEqual(settings.sse_max_clients, 64)
        self.assertEqual(settings.vision_fps, 5.0)
        self.assertEqual(settings.errors, [])
        self.assertEqual(settings.cors_origin_list, ["*"])

    def test_video_source_value(self) -> None:
        self.assertEqual(Settings(env={"VIDEO_SOURCE": "0"}).video_source_value, 0)
        self.assertEqual(
            Settings(env={"VIDEO_SOURCE": "rtsp://cam/live"}).video_source_value,
            "rtsp://cam/live",
        )


class ValidationTests(unittest.TestCase):
    def test_invalid_source_falls_back_to_mock(self) -> None:
        settings = Settings(env={"SEAT_SOURCE": "camera"})
        self.assertEqual(settings.source, "mock")
        self.assertEqual(len(settings.errors), 1)
        self.assertIn("SEAT_SOURCE", settings.errors[0])

    def test_invalid_number_falls_back(self) -> None:
        settings = Settings(env={"PUSH_INTERVAL": "fast"})
        self.assertEqual(settings.push_interval, 0.5)
        self.assertTrue(settings.errors)

    def test_out_of_range_rejected(self) -> None:
        settings = Settings(env={"VISION_FPS": "500"})
        self.assertEqual(settings.vision_fps, 5.0)
        self.assertIn("VISION_FPS", settings.errors[0])

    def test_invalid_bool_falls_back(self) -> None:
        settings = Settings(env={"VIDEO_LOOP": "maybe"})
        self.assertTrue(settings.video_loop)
        self.assertTrue(settings.errors)

    def test_cors_list(self) -> None:
        settings = Settings(env={"CORS_ORIGINS": "http://a, http://b"})
        self.assertEqual(settings.cors_origin_list, ["http://a", "http://b"])


class DescribeTests(unittest.TestCase):
    def test_describe_contains_key_fields(self) -> None:
        data = Settings(env={"SEAT_SOURCE": "file"}).describe()
        self.assertEqual(data["source"], "file")
        self.assertIn("push_interval", data)
        self.assertIn("errors", data)
        # 路径统一转成字符串，方便 JSON 序列化
        self.assertIsInstance(data["state_file"], str)

    def test_log_lines_are_readable(self) -> None:
        lines = Settings(env={}).log_lines()
        self.assertTrue(any(line.startswith("source=") for line in lines))

    def test_describe_masks_video_source_credentials(self) -> None:
        """启动日志与 /api/metrics 都读 describe()，RTSP 密码不能出现在里面。"""
        settings = Settings(env={"VIDEO_SOURCE": "rtsp://admin:s3cret@10.0.0.2/live"})
        data = settings.describe()
        self.assertEqual(data["video_source"], "rtsp://***@10.0.0.2/live")
        self.assertNotIn("s3cret", json.dumps(data, ensure_ascii=False))
        self.assertNotIn("s3cret", "\n".join(settings.log_lines()))


if __name__ == "__main__":
    unittest.main()
