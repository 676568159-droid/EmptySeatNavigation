# Changelog

## [Unreleased] - 2026-12-07

### Added（成员7 林诗涵）

- `tests/`：pytest 测试框架、50 个单元测试、21 个集成测试、`tests/README.md`。
- `docs/test-plan.md`、`docs/test-report.md`：测试计划与执行结果。
- `docs/deployment.md`：三种数据源、Windows/Linux 部署、假 RTSP、FAQ。
- `docs/compliance.md`：数据流、隐私措施、审批流程、许可证。
- `docs/data-card.md`：数据集模板（待成员4 填充）。
- `docs/demo-script.md`：5 分钟演示流程与故障兜底。
- `docs/project-report.md`：报告骨架与章节分工。
- `docs/glossary.md`：术语表。
- `scripts/setup.sh`、`scripts/run.sh`：Linux/macOS 启动脚本。
- `scripts/check_env.py`：环境自检。
- `scripts/replay/start_fake_rtsp.sh`、`stop_fake_rtsp.sh`：假 RTSP。
- `scripts/data/validate_config.py`、`validate_state.py`：配置/状态校验。
- `scripts/test/run_smoke.sh`、`run_all.sh`：测试入口。
- `scripts/demo/preflight_check.sh`：答辩前检查。
- `scripts/redact.py`：RTSP 等 URL 凭据脱敏。
- `tests/unit/test_check_env.py`、`tests/unit/test_validate_state.py`：脱敏输出与布尔计数回归测试。

### Changed（成员7 林诗涵）

- `scripts/setup.ps1`、`scripts/run.ps1`：移除硬编码 `D:\venvs`，支持 `VENV_DIR`，默认 `.venv`，兼容旧路径。
- `scripts/run.ps1`：增加 `-Source` 取值校验。

### Fixed（成员7 林诗涵）

- 合并主线 `1c58fb4`（成员2/3/5）与 `7224608`（#8），适配成员5 的 SSE `retry/id` 首帧；#8 恢复无 `polygon` 座位的 center 兜底后，测试同步覆盖 center-only 与短 polygon，全仓 212 个测试通过。
- `scripts/demo/preflight_check.sh`：SSE 首事件不再只看前两行，改为跳过 `retry`/`id`/空行/注释并解析第一个完整事件块，补端到端回归测试。
- `scripts/test/run_all.sh`：同时运行 `tests/` 与 `backend/tests/`，修复 `unittest discover` 漏跑 pytest 用例的问题。
- `scripts/check_env.py`、`vision/pipeline.py`：`VIDEO_SOURCE` 中的 RTSP 账号密码在输出和日志里替换为 `***`。
- `tests/requirements-dev.txt`：锁定已验证的 fastapi 0.141.1 / starlette 1.3.1 / httpx 0.28.1 / pytest 9.1.1 / uvicorn 0.44.0，避免 TestClient 因依赖漂移报 `requires the httpx2 package`。
- `tests/requirements-dev.txt`：补 `Pillow==13.0.0`、`opencv-python-headless==4.13.0.92`，修复成员4 数据脚本测试在干净环境收集时报 `No module named 'PIL'/'cv2'`。
- `scripts/data/validate_state.py`：拒绝把 `true` / `false` 当作计数。
- `docs/compliance.md`：区分在线服务与离线演示视频，补充 `demo_tracking.py` 的输出位置、授权、脱敏与删除要求。

### Notes

- 未修改 `backend/`、`frontend/`、`config/` 和 `docs/api.md`；`vision/` 仅改动 `pipeline.py` 的日志脱敏。
- 自动化测试基于最新 main `7224608`（含 #8），包含成员2 的跟踪回归测试。

## [0.1.0] - 初始提交

- 项目骨架、数据契约、FastAPI + SSE、静态前端。
- mock / file / vision 三种数据源。
- 座位生成器、浏览器标注工具。
- 视觉流水线骨架与冒烟测试。
