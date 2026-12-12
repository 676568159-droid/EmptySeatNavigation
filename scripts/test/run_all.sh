#!/usr/bin/env bash
# 一键运行：pytest + 冒烟测试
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

cd "$ROOT"
echo "== pytest: tests =="
"$PY" -m pytest -c tests/pytest.ini tests

echo ""
echo "== pytest: backend/tests =="
"$PY" -m pytest -c tests/pytest.ini backend/tests

echo ""
echo "== smoke =="
"$PY" tests/smoke.py
