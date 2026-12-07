#!/usr/bin/env bash
# 答辩前检查：服务、接口、SSE、座位配置是否就绪
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BASE="${BASE:-http://127.0.0.1:8000}"
FAILED=0

check() {
  local name="$1"
  shift
  if "$@" >/dev/null 2>&1; then
    echo "PASS  $name"
  else
    echo "FAIL  $name"
    FAILED=$((FAILED + 1))
  fi
}

# 跳过 retry/id/空行/注释，解析第一个完整事件块，避免首帧顺序变化导致误报
sse_first_event_ok() {
  local stream
  stream="$(curl --max-time 3 -sN "$BASE/api/stream" || true)"
  awk '
    /^[[:space:]]*$/ { if (found) exit 0; next }
    /^:/ { next }
    /^event:[[:space:]]*state[[:space:]]*$/ { found = 1 }
    END { exit(found ? 0 : 1) }
  ' <<< "$stream"
}

echo "检查地址: $BASE"
echo ""

check "健康检查 /healthz" curl -fsS "$BASE/healthz"
check "API 健康 /api/health" curl -fsS "$BASE/api/health"
check "座位布局 /api/config" curl -fsS "$BASE/api/config"
check "当前状态 /api/state" curl -fsS "$BASE/api/state"
check "SSE 首事件" sse_first_event_ok
check "首页" curl -fsS "$BASE/"

echo ""
if [ "$FAILED" -gt 0 ]; then
  echo "结果: $FAILED 项失败。"
  echo "建议先确认服务已启动、端口正确，并准备 mock 兜底："
  echo "  SEAT_SOURCE=mock scripts/run.sh"
  exit 1
fi

echo "结果: 全部通过。"
echo ""
echo "演示前提醒:"
echo "  1. 提前录屏备份，避免现场网络/摄像头问题。"
echo "  2. 算法异常时切换 SEAT_SOURCE=mock。"
echo "  3. 确认浏览器全屏（F）和分辨率。"
