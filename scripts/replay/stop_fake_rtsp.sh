#!/usr/bin/env bash
# 停止 start_fake_rtsp.sh 启动的 MediaMTX / FFmpeg 进程。
set -euo pipefail

PID_FILE="${TMPDIR:-/tmp}/emptyseat-fake-rtsp.pids"

if [ ! -f "$PID_FILE" ]; then
  echo "没有找到运行中的模拟 RTSP。"
  exit 0
fi

while read -r pid; do
  [ -z "$pid" ] && continue
  if kill -0 "$pid" >/dev/null 2>&1; then
    kill "$pid" >/dev/null 2>&1 || true
  fi
done < "$PID_FILE"

rm -f "$PID_FILE"
echo "模拟 RTSP 已停止。"
