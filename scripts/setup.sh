#!/usr/bin/env bash
# 一次性环境准备（Linux / macOS / Git Bash）
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_DIR="${VENV_DIR:-$ROOT/.venv}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
WITH_VISION=0

for arg in "$@"; do
  case "$arg" in
    --vision) WITH_VISION=1 ;;
    -h|--help)
      echo "用法: scripts/setup.sh [--vision]"
      echo "  VENV_DIR   虚拟环境目录，默认 <repo>/.venv"
      echo "  PYTHON_BIN Python 解释器，默认 python3"
      exit 0
      ;;
    *)
      echo "未知参数: $arg" >&2
      exit 2
      ;;
  esac
done

if [ ! -d "$VENV_DIR" ]; then
  echo "创建虚拟环境: $VENV_DIR"
  "$PYTHON_BIN" -m venv "$VENV_DIR"
fi

if [ -x "$VENV_DIR/bin/python" ]; then
  PY="$VENV_DIR/bin/python"
elif [ -x "$VENV_DIR/Scripts/python.exe" ]; then
  PY="$VENV_DIR/Scripts/python.exe"
else
  echo "找不到虚拟环境里的 Python: $VENV_DIR" >&2
  exit 1
fi

"$PY" -m pip install --upgrade pip
"$PY" -m pip install -r "$ROOT/backend/requirements.txt"

if [ "$WITH_VISION" -eq 1 ]; then
  echo "安装视觉依赖（opencv / ultralytics）..."
  "$PY" -m pip install -r "$ROOT/vision/requirements-vision.txt"
fi

echo ""
echo "完成。下一步:"
echo "  scripts/run.sh                 # mock 数据源"
echo "  SEAT_SOURCE=file scripts/run.sh # file 数据源"
echo "  scripts/check_env.py           # 环境自检"
