# 测试报告

- 负责人：成员7 林诗涵
- 执行日期：2026-12-07
- 基线：`1c58fb4`（已合并成员2/3/5 的提交）
- 状态：自动化测试已完成；真机与视觉精度待补

## 1. 执行环境

| 项 | 值 |
|---|---|
| 操作系统 | Linux |
| Python | 3.14.8 |
| fastapi | 0.141.1 |
| starlette | 1.3.1 |
| uvicorn | 0.44.0 |
| pytest | 9.1.1 |
| httpx | 0.28.1 |
| numpy | 2.5.3 |
| 数据源 | `mock`、`file`、临时 uvicorn |
| 硬件 | CPU，无 GPU |

> <br />

## 2. 结果汇总

```text
196 passed
tests/         100 passed
backend/tests/  96 passed
```

| 范围 | 数量 | 结果 |
|---|---:|---|
| `tests/unit/`（成员7） | 49 | 全部通过 |
| `tests/integration/`（成员7） | 9 | 全部通过 |
| `tests/test_member2_tracking.py` | 3 | 全部通过 |
| `tests/` 根目录成员3 回归 | 39 | 全部通过 |
| `backend/tests/`（成员5） | 96 | 全部通过 |
| **合计** | **196** | **0 失败** |

测试输出中的 warning 均为依赖库弃用提示（starlette/httpx、websockets），不影响功能。

## 3. 已覆盖

| 模块 | 覆盖内容 |
|---|---|
| `vision/seat_mapping.py` | 多边形内/外、点数不足、最近邻兜底、阈值外不分配、多人同座；polygon 为必填字段 |
| `vision/state_machine.py` | 确认/释放帧数、闪烁不切换、时间戳、置信度归零、未知座位 |
| `vision/tracker.py` | IoU、ID 稳定、新目标 ID、丢失淘汰、只返回可见轨迹 |
| `vision/detector.py` | `foot/center` 计算、MockDetector 可复现、YOLO 缺依赖提示 |
| `backend/app/snapshot.py` | 统计一致性、未知座位、空布局 |
| `backend/app/store.py` | 版本号递增、并发 publish 不丢版本 |
| `backend/app/sources.py` | file 文件不存在/未变化/坏 JSON/错误结构、vision 失败降级 |
| API | health、config、state、stats、静态资源、404、版本递增 |
| file 模式 | 合法状态更新、坏文件保留上一个快照 |
| SSE | 首事件为 `event: state`，payload 含 stats/version |
| `scripts/check_env.py` | 环境变量输出脱敏：`rtsp://user:pass@host` 打印为 `rtsp://***@host` |
| `scripts/data/validate_state.py` | 布尔计数（`total: true`）被拒绝、统计一致性 |

## 4. 关键结论

1. **数据契约一致**：`stats.total == len(config.seats) == len(state.seats)`，`occupied + free == total`。
2. **坏文件不拖垮服务**：`data/state.json` 写入非法 JSON 后，`/api/health` 仍为 200，状态保持上一个快照。
3. **降级路径可测**：`vision` 初始化抛异常时会回退 `MockSource`；YOLO 缺失时视觉流水线内部使用 `MockDetector`。
4. **版本号可靠**：后台发布循环下，`/api/state.version` 单调递增。
5. **成员2 的跟踪回归通过**：近距离目标、短暂遮挡后的 ID 稳定性测试全部通过。

## 5. 本轮发现并处理的问题

| 问题 | 处理 |
|---|---|
| `setup.ps1`/`run.ps1` 写死 `D:\venvs\EmptySeatNavigation` | 改为 `VENV_DIR` 优先、兼容旧路径、默认项目下 `.venv` |
| 缺少 Linux/macOS 启动方式 | 新增 `scripts/setup.sh`、`scripts/run.sh` |
| 没有环境自检 | 新增 `scripts/check_env.py` |
| 没有假 RTSP，vision 模式难联调 | 新增 `scripts/replay/*.sh` |
| 座位配置/状态文件无校验 | 新增 `scripts/data/validate_config.py`、`validate_state.py` |
| `smoke.py` 固定端口、断言中文文案 | 暂保留原脚本；新增 pytest 测试覆盖契约，后续可再改 smoke |
| `check_env.py` 原样打印 `VIDEO_SOURCE`，RTSP 账号密码会泄露 | 新增 `scripts/redact.py` 脱敏，`check_env` 与 `vision/pipeline.py` 日志统一调用，并补输出测试 |
| 测试依赖未锁定，不同环境解析到不兼容的 FastAPI/Starlette | `tests/requirements-dev.txt` 锁定 fastapi 0.141.1 / starlette 1.3.1 / httpx 0.28.1 / pytest 9.1.1 / uvicorn 0.44.0 |
| `validate_state.py` 把 `true` 当作计数 1 | 增加 `_is_count`，显式拒绝 bool，并补回归测试 |
| 合规文档称“画面不落盘”，但离线演示会生成 mp4 | `docs/compliance.md` 新增 3.1 节，区分在线服务与 `demo_tracking.py`，说明输出位置、授权、脱敏与删除要求 |
| 合并 main 后成员5 的 SSE 首帧变为 `retry:` + `id:` + `event:` | SSE 测试改为跳过注释/`retry`/`id`，解析第一个完整事件块 |
| 成员3 重构后无 `polygon` 的座位不再按中心点兜底 | 测试改为断言新契约（polygon 必填），并在测试与文档标注 |
| 主干 `vision` 已依赖 numpy，测试环境未声明 | `tests/requirements-dev.txt` 补 `numpy==2.5.3` |
| 测试入口割裂：`unittest discover` 不收集成员7 的 pytest 函数用例 | `scripts/test/run_all.sh` 同时运行 `tests/` 与 `backend/tests/`，运行手册同步更新 |

## 6. 未覆盖 / 待补

| 项 | 原因 | 责任 |
|---|---|---|
| 真实食堂画面下的检测精度 | 当前 `data/raw` 为空 | 成员2/3/4 |
| YOLO mAP / MOTA | 需要标注集和训练环境 | 成员2/4 |
| 前端视觉与交互 | 需要浏览器人工走查 | 成员6 |
| 多摄像头并发 | 当前单机单路为主 | 成员5/成员7 林诗涵 |
| 长时间运行内存 | 需要 30 分钟以上跑机 | 成员7 林诗涵 |
| 真机部署 | 需要答辩机器/摄像头 | 成员7 林诗涵 |

## 7. 风险与建议

1. **不要把 mock 结果写成真实精度**。报告中要区分“系统联调通过”和“真实场景准确率”。
2. **CORS 当前为 `*` 且接口无鉴权**，只适合内网/演示；部署文档已标注。
3. **vision 降级语义**：缺 YOLO 时仍显示 `source=vision`，但内部是 MockDetector；演示时要说明，避免误解。
4. **答辩兜底**：提前录屏 + `SEAT_SOURCE=mock`。

## 8. 复现命令

```bash
pip install -r tests/requirements-dev.txt
bash scripts/test/run_all.sh

# 或分步执行
python -m pytest -c tests/pytest.ini tests
python -m pytest -c tests/pytest.ini backend/tests
python tests/smoke.py
python scripts/check_env.py
python scripts/data/validate_config.py
```
