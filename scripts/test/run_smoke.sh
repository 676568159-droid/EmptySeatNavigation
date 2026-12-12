#!/usr/bin/env bash
# 运行原有的冒烟测试（真实起 uvicorn）
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VENV_DIR="${VENV_DIR:-$ROOT/.venv}"

if [ -x "$VENV_DIR/bin/python" ]; then
  PY="$VENV_DIR/bin/python"
elif [ -x "$VENV_DIR/Scripts/python.exe" ]; then
  PY="$VENV_DIR/Scripts/python.exe"
else
  PY="${PYTHON_BIN:-python3}"
fi

export PYTHONPATH="$ROOT"
cd "$ROOT"
exec "$PY" tests/smoke.py
