# Changelog

## [Unreleased] - 2026-12-04

### Added（成员7 林诗涵）

- `tests/`：pytest 测试框架、42 个单元测试、9 个集成测试、`tests/README.md`。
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

### Changed（成员7 林诗涵）

- `scripts/setup.ps1`、`scripts/run.ps1`：移除硬编码 `D:\venvs`，支持 `VENV_DIR`，默认 `.venv`，兼容旧路径。
- `scripts/run.ps1`：增加 `-Source` 取值校验。

### Notes

- 未修改 `backend/`、`vision/`、`frontend/`、`config/` 和 `docs/api.md`。
- 自动化测试基于 `57f6327`，包含成员2 的跟踪回归测试。

## [0.1.0] - 初始提交

- 项目骨架、数据契约、FastAPI + SSE、静态前端。
- mock / file / vision 三种数据源。
- 座位生成器、浏览器标注工具。
- 视觉流水线骨架与冒烟测试。
