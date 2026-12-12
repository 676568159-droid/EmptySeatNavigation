# 测试说明（成员7 林诗涵）

这套测试不需要摄像头、模型或 GPU，默认只依赖后端轻量环境；数据脚本相关测试额外需要 Pillow 与 OpenCV（已在 `tests/requirements-dev.txt` 声明）。

`tests/requirements-dev.txt` 已锁定验证过的版本组合（fastapi 0.141.1 / starlette 1.3.1 / httpx 0.28.1 / pytest 9.1.1 / uvicorn 0.44.0 / numpy 2.5.3 / Pillow 13.0.0 / opencv-python-headless 4.13.0.92），避免不同环境解析到不兼容依赖。

## 安装

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r tests/requirements-dev.txt
```

Windows PowerShell：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r tests\requirements-dev.txt
```

## 运行

```bash
# 全部测试
python -m pytest -c tests/pytest.ini tests

# 只跑单元测试
python -m pytest -c tests/pytest.ini tests/unit

# 只跑接口 / file 数据源 / SSE
python -m pytest -c tests/pytest.ini tests/integration

# 后端测试（成员5，96 个）
python -m pytest -c tests/pytest.ini backend/tests

# 一键（tests + backend/tests + 冒烟）
bash scripts/test/run_all.sh

# 原有冒烟测试（真实起 uvicorn）
python tests/smoke.py

# 稳定性长跑（默认 30 分钟，对应 PF-03）
python scripts/test/stability_probe.py --seconds 60    # 先冒烟
python scripts/test/stability_probe.py --seconds 1800 --json-out /tmp/stability.json
```

## 覆盖范围

| 目录 | 内容 |
|---|---|
| `tests/unit/` | 座位映射、状态机、跟踪器、快照、状态仓库、模拟器、检测器、数据源、自检脱敏、state 校验 |
| `tests/integration/` | API 契约、静态资源、file 数据源、坏文件容错；`/api/source`、`/api/history`、`/api/metrics`；SSE 首帧/补发/503/多客户端/慢客户端 |
| `tests/smoke.py` | 真实 uvicorn 的冒烟检查 |

## 约定

- 测试使用 4 个座位的小型布局，不依赖 `config/seats.json` 的 48 个座位。
- `StateStore` 是全局单例，`conftest.py` 会在每个测试前重置版本号。
- 需要 `opencv` / `ultralytics` 的测试标记为 `@pytest.mark.vision`，默认不跑。
- 不提交真实视频、模型权重和 `data/state.json`，相关内容已在 `.gitignore` 中忽略。

## 已知限制

- 没有真实食堂录像，检测精度不在本套测试的断言范围内。
- 视觉模块只测纯逻辑（映射、状态机、跟踪、Mock 检测器），YOLO 推理需要成员2/3 的评测数据。
- 前端只测静态资源可访问，页面视觉与交互由成员6 验证。
- 长跑稳定性在 `mock` + 本机回环下执行；真实摄像头/YOLO 的长时间占用需在答辩机器上另测。
