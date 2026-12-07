#!/usr/bin/env bash
# 用本地视频模拟 RTSP 摄像头，方便没有摄像头时联调 vision 模式。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VIDEO="${1:-${VIDEO:-$ROOT/data/raw/demo.mp4}}"
STREAM_NAME="${STREAM_NAME:-cam_01}"
RTSP_PORT="${RTSP_PORT:-8554}"
PID_FILE="${TMPDIR:-/tmp}/emptyseat-fake-rtsp.pids"
LOG_DIR="${TMPDIR:-/tmp}/emptyseat-fake-rtsp"

if ! command -v mediamtx >/dev/null 2>&1; then
  echo "缺少 mediamtx，请先安装: https://github.com/bluenviron/mediamtx" >&2
  exit 1
fi
if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "缺少 ffmpeg，请先安装。" >&2
  exit 1
fi
if [ ! -f "$VIDEO" ]; then
  echo "视频不存在: $VIDEO" >&2
  echo "把一段演示视频放到 data/raw/demo.mp4，或传入路径。" >&2
  exit 1
fi

# 清理上一次的推流
if [ -f "$PID_FILE" ]; then
  "$ROOT/scripts/replay/stop_fake_rtsp.sh" || true
fi

mkdir -p "$LOG_DIR"
: > "$PID_FILE"

cleanup() {
  "$ROOT/scripts/replay/stop_fake_rtsp.sh" >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

mediamtx >"$LOG_DIR/mediamtx.log" 2>&1 &
echo $! >> "$PID_FILE"

# 等 MediaMTX 监听端口
for _ in $(seq 1 30); do
  if (echo >"/dev/tcp/127.0.0.1/$RTSP_PORT") >/dev/null 2>&1; then
    break
  fi
  sleep 0.2
done

ffmpeg -hide_banner -loglevel warning \
  -re -stream_loop -1 -i "$VIDEO" \
  -c copy -f rtsp "rtsp://127.0.0.1:$RTSP_PORT/$STREAM_NAME" \
  >"$LOG_DIR/ffmpeg.log" 2>&1 &
echo $! >> "$PID_FILE"

echo "模拟 RTSP 已启动:"
echo "  rtsp://127.0.0.1:$RTSP_PORT/$STREAM_NAME"
echo "  日志: $LOG_DIR"
echo "  停止: $ROOT/scripts/replay/stop_fake_rtsp.sh"
echo ""
echo "用法示例:"
echo "  SEAT_SOURCE=vision VIDEO_SOURCE=rtsp://127.0.0.1:$RTSP_PORT/$STREAM_NAME scripts/run.sh"

wait
