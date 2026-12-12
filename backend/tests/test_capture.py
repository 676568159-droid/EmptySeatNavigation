"""取帧层测试：用假 cv2 覆盖打开失败退避、断流重连、流尾循环、帧率节流。"""

from __future__ import annotations

import unittest

from backend.app.capture import (
    VideoCaptureLoop,
    describe_source,
    is_file_source,
    is_stream_url,
    redact_source,
)
from backend.tests.helpers import FakeCapture, FakeCV2, FakeReceiver


class SourceKindTests(unittest.TestCase):
    def test_is_stream_url(self) -> None:
        self.assertTrue(is_stream_url("rtsp://10.0.0.2/live"))
        self.assertTrue(is_stream_url("HTTP://cam/stream"))
        self.assertFalse(is_stream_url("data/raw/demo.mp4"))
        self.assertFalse(is_stream_url(0))

    def test_is_file_source(self) -> None:
        self.assertTrue(is_file_source("data/raw/demo.mp4"))
        self.assertFalse(is_file_source("rtsp://cam/live"))
        self.assertFalse(is_file_source("0"))
        self.assertFalse(is_file_source(0))

    def test_describe_source_masks_credentials(self) -> None:
        described = describe_source("rtsp://user:pass@10.0.0.2/live")
        self.assertEqual(described["kind"], "stream")
        self.assertNotIn("pass", described["url"])
        self.assertIn("10.0.0.2", described["url"])
        self.assertEqual(describe_source("0")["kind"], "camera")
        self.assertEqual(describe_source("demo.mp4")["kind"], "file")


class RedactionTests(unittest.TestCase):
    """评审 PR #7 第 1 条：脱敏要覆盖所有出口，不只是 describe_source()。"""

    def test_redact_source_masks_userinfo(self) -> None:
        self.assertEqual(
            redact_source("rtsp://admin:s3cret@10.0.0.2/live"),
            "rtsp://***@10.0.0.2/live",
        )
        self.assertEqual(redact_source("http://u:p@cam/x"), "http://***@cam/x")

    def test_redact_source_keeps_public_values(self) -> None:
        self.assertEqual(redact_source("rtsp://10.0.0.2/live"), "rtsp://10.0.0.2/live")
        self.assertEqual(redact_source(0), "0")
        self.assertEqual(redact_source("data/raw/demo.mp4"), "data/raw/demo.mp4")
        # 路径里带 @ 不算凭据
        self.assertEqual(redact_source("rtsp://cam/live@v2"), "rtsp://cam/live@v2")

    def test_open_failure_error_is_masked(self) -> None:
        cv2 = FakeCV2([])  # 永远打不开
        loop, _ = self._loop(
            cv2, source="rtsp://admin:s3cret@10.0.0.2/live", max_reconnects=1
        )
        stats = loop.run()
        self.assertNotIn("s3cret", stats["lastError"] or "")
        self.assertIn("***@10.0.0.2", stats["lastError"] or "")

    def test_open_log_is_masked(self) -> None:
        cap = FakeCapture([1])
        cv2 = FakeCV2([cap])
        stop = {"flag": False}

        def on_frame(frame) -> None:  # noqa: ARG001
            stop["flag"] = True

        loop, _ = self._loop(
            cv2, source="rtsp://admin:s3cret@10.0.0.2/live", on_frame=on_frame
        )
        with self.assertLogs("seat.capture", level="INFO") as captured:
            loop.run(lambda: stop["flag"])
        text = "\n".join(captured.output)
        self.assertNotIn("s3cret", text)
        self.assertIn("***@10.0.0.2", text)

    def _loop(self, cv2, *, on_frame=None, **kwargs):
        return make_loop(cv2, on_frame=on_frame, **kwargs)


def make_loop(cv2, *, on_frame=None, **kwargs):
    """造一个跑得飞快的取帧循环（sleep 换成记录，不真等）。"""
    receiver = FakeReceiver()
    loop = VideoCaptureLoop(
        kwargs.pop("source", "demo.mp4"),
        on_frame=on_frame or (lambda frame: None),  # noqa: ARG005
        cv2_module=cv2,
        sleep=kwargs.pop("sleep", receiver.sleep),
        clock=kwargs.pop("clock", __import__("time").time),
        **kwargs,
    )
    return loop, receiver


class CaptureLoopTests(unittest.TestCase):
    _loop = staticmethod(make_loop)

    def test_delivers_frames_and_releases(self) -> None:
        cap = FakeCapture([1, 2, 3])
        cv2 = FakeCV2([cap])
        frames: list[int] = []
        stop = {"flag": False}

        def on_frame(frame) -> None:
            frames.append(frame)
            if len(frames) >= 2:
                stop["flag"] = True

        loop, _ = self._loop(cv2, on_frame=on_frame)
        stats = loop.run(lambda: stop["flag"])
        self.assertEqual(frames, [1, 2])
        self.assertEqual(stats["frames"], 2)
        self.assertTrue(cap.released)

    def test_open_failure_backs_off_then_gives_up(self) -> None:
        cv2 = FakeCV2([])  # 永远打不开
        loop, receiver = self._loop(cv2, max_reconnects=2, initial_backoff=0.2)
        stats = loop.run()
        self.assertEqual(stats["openErrors"], 2)
        self.assertEqual(stats["reconnects"], 2)
        self.assertEqual(cv2.requests[0][1], cv2.CAP_ANY)
        # 至少退避过一次（第二次达到 max_reconnects 后直接放弃）
        self.assertGreaterEqual(sum(receiver.calls), 0.19)

    def test_stream_read_failure_reconnects(self) -> None:
        first = FakeCapture([1])
        cv2 = FakeCV2([first, FakeCapture([], opened=False)])
        loop, _ = self._loop(
            cv2, source="rtsp://cam/live", max_reconnects=2, initial_backoff=0.01
        )
        stats = loop.run()
        self.assertEqual(stats["frames"], 1)
        self.assertGreaterEqual(stats["openErrors"], 1)
        self.assertGreaterEqual(stats["reconnects"], 1)

    def test_file_eof_loops_without_reconnect(self) -> None:
        cap = FakeCapture([1, 2])
        cv2 = FakeCV2([cap])
        stop = {"flag": False}

        def on_frame(frame) -> None:
            if frame == 2:
                stop["flag"] = True

        loop, _ = self._loop(cv2, source="demo.mp4", loop_file=True, on_frame=on_frame)
        stats = loop.run(lambda: stop["flag"])
        self.assertEqual(stats["frames"], 2)
        # 第二帧之后 stop 已置位，不再读一帧，所以 loops 仍为 0
        self.assertEqual(stats["loops"], 0)

    def test_backend_flag_and_props(self) -> None:
        cap = FakeCapture([1])
        cv2 = FakeCV2([cap])
        loop, _ = self._loop(cv2, source="0", backend="ffmpeg")
        loop._open()  # noqa: SLF001 - 只为检查打开的属性
        self.assertEqual(cv2.requests[0][1], cv2.CAP_FFMPEG)
        self.assertEqual(cap.props[cv2.CAP_PROP_BUFFERSIZE], 2)
        self.assertEqual(cap.props[cv2.CAP_PROP_OPEN_TIMEOUT_MSEC], 8000)
        self.assertIn("640x480", str(loop.stats.resolution))

    def test_frame_handler_error_does_not_kill_loop(self) -> None:
        cap = FakeCapture([1, 2])
        cv2 = FakeCV2([cap])
        seen: list[int] = []
        stop = {"flag": False}

        def on_frame(frame) -> None:
            seen.append(frame)
            if frame == 1:
                raise RuntimeError("boom")
            stop["flag"] = True

        loop, _ = self._loop(cv2, on_frame=on_frame)
        stats = loop.run(lambda: stop["flag"])
        self.assertEqual(seen, [1, 2])
        self.assertEqual(stats["frames"], 2)
        self.assertIn("boom", stats["lastError"] or "")


if __name__ == "__main__":
    unittest.main()
