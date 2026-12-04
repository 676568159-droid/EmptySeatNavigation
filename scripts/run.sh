#!/usr/bin/env bash
# 启动开发服务器（Linux / macOS / Git Bash）
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_DIR="${VENV_DIR:-$ROOT/.venv}"
SEAT_SOURCE="${SEAT_SOURCE:-mock}"
PORT="${PORT:-8000}"
RELOAD="${RELOAD:-0}"

if [ -x "$VENV_DIR/bin/python" ]; then
  PY="$VENV_DIR/bin/python"
elif [ -x "$VENV_DIR/Scripts/python.exe" ]; then
  PY="$VENV_DIR/Scripts/python.exe"
elif command -v python3 >/dev/null 2>&1; then
  echo "警告: 未找到虚拟环境 $VENV_DIR，使用系统 python3" >&2
  PY="python3"
else
  echo "找不到 Python，请先运行: scripts/setup.sh" >&2
  exit 1
fi

case "$SEAT_SOURCE" in
  mock|file|vision) ;;
  *)
    echo "SEAT_SOURCE 只能是 mock / file / vision，当前: $SEAT_SOURCE" >&2
    exit 2
    ;;
esac

export PYTHONPATH="$ROOT"
export SEAT_SOURCE

ARGS=(-m uvicorn backend.app.main:app --host 127.0.0.1 --port "$PORT")
if [ "$RELOAD" = "1" ]; then
  ARGS+=(--reload)
fi

echo "EmptySeatNavigation -> http://127.0.0.1:$PORT  (source=$SEAT_SOURCE)"
cd "$ROOT"
exec "$PY" "${ARGS[@]}"
