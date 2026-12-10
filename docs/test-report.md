# 测试报告

- 负责人：成员7 林诗涵
- 执行日期：2026-12-07
- 基线：`7224608`（main，含 #8）+ `feat/m7-delivery`（P0/P1/P2）
- 状态：自动化测试、并发限流与 30 分钟稳定性长跑已完成；真机与视觉精度待补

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
212 passed
tests/         116 passed
backend/tests/  96 passed
```

| 范围 | 数量 | 结果 |
|---|---:|---|
| `tests/unit/`（成员7） | 50 | 全部通过 |
| `tests/integration/`（成员7） | 21 | 全部通过 |
| `tests/test_member2_tracking.py` | 3 | 全部通过 |
| `tests/` 根目录成员3 回归 | 42 | 全部通过 |
| `backend/tests/`（成员5） | 96 | 全部通过 |
| **合计** | **212** | **0 失败** |

测试输出中的 warning 均为依赖库弃用提示（starlette/httpx、websockets），不影响功能。

## 3. 已覆盖

| 模块 | 覆盖内容 |
|---|---|
| `vision/seat_mapping.py` | 多边形内/外、无效/短 polygon 返回 `False`、center 兜底（含 center-only 座位）、阈值外不分配、多人同座 |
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
| `/api/source`（跨层） | mock/file/vision 三种 `detail`；`simulated` 标记；vision 初始化失败降级为 mock 时暴露 `fallbackReason` |
| `/api/history`（跨层） | 字段契约、`limit`、`since` 按版本过滤、`items` 与 `/api/state` 同构 |
| `/api/metrics`（跨层） | JSON 字段、Prometheus 文本、根路径 `/metrics`、`store/config/sse` 摘要 |
| SSE 补强（跨层） | 首帧 `retry:` + `id:` + `event: state`、`Last-Event-ID` 补发、超过 `SSE_MAX_CLIENTS` 返回 503 + `Retry-After: 5`、8 客户端并发、慢客户端不阻塞发布 |
| 降级语义（跨层） | file 状态文件缺失时 `/api/health` 与 `/api/source` 同为 degraded；文件恢复后回到 ok |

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
| 测试依赖未锁定，不同环境解析到不兼容的 FastAPI/Starlette | `tests/requirements-dev.txt` 锁定 fastapi 0.141.1 / starlette 1.3.1 / httpx 0.28.1 / pytest 9.1.1 / uvicorn 0.44.0；数据脚本测试另加 Pillow 13.0.0 / opencv-python-headless 4.13.0.92 |
| `validate_state.py` 把 `true` 当作计数 1 | 增加 `_is_count`，显式拒绝 bool，并补回归测试 |
| 合规文档称“画面不落盘”，但离线演示会生成 mp4 | `docs/compliance.md` 新增 3.1 节，区分在线服务与 `demo_tracking.py`，说明输出位置、授权、脱敏与删除要求 |
| 合并 main 后成员5 的 SSE 首帧变为 `retry:` + `id:` + `event:` | SSE 测试改为跳过注释/`retry`/`id`，解析第一个完整事件块 |
| 成员3 曾移除无 `polygon` 座位的中心点兜底 | #8 恢复兼容后，测试改为断言 center-only 与短 polygon 均按 `center` 兜底；严格的 `Seat`/`SeatMap` 校验仍要求 polygon |
| `preflight_check.sh` 只看 SSE 前两行，首帧为 `retry:` 时误报 | 跳过 `retry`/`id`/空行/注释，解析第一个完整事件块，并补端到端回归测试 |
| 主干 `vision` 已依赖 numpy，测试环境未声明 | `tests/requirements-dev.txt` 补 `numpy==2.5.3` |
| 成员4 数据脚本测试依赖 `PIL` / `cv2` 未声明 | `tests/requirements-dev.txt` 补 `Pillow==13.0.0`、`opencv-python-headless==4.13.0.92`；干净环境可正常收集运行 |
| 测试入口割裂：`unittest discover` 不收集成员7 的 pytest 函数用例 | `scripts/test/run_all.sh` 同时运行 `tests/` 与 `backend/tests/`，运行手册同步更新 |

## 6. 性能与稳定性（P2）

### 6.1 延迟测量（短时）

- 执行日期：2026-12-07
- 环境：Linux / CPU / 本机回环；`mock` 数据源；不经过真实摄像头与浏览器渲染
- 命令：

```bash
SEAT_SOURCE=mock PUSH_INTERVAL=0.2 \
  python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8765
python -m backend.tools.latency_probe --url http://127.0.0.1:8765 --seconds 10 --json
```

| 指标 | 结果 |
|---|---:|
| 采样时长 | 10 s |
| 收到状态事件 | 50 条 |
| 端到端延迟 p50 | 0.4 ms |
| 端到端延迟 p95 | 0.6 ms |
| 端到端延迟 max | 53.2 ms |
| 推送间隔 p50 | 200.1 ms |
| 服务端发布延迟 p95（`/api/health.latencyP95Ms`） | 0.244 ms |

说明：

1. `e2e_ms` = 客户端收到事件的时刻 − 快照 `ts`，包含视觉侧 `1/fps` 的采样间隔，因此下限约等于一个推送周期（本次 200 ms）。
2. `max=53.2 ms` 出现在首条事件（连接建立/预热），不具代表性；稳态 p95 为 0.6 ms。
3. 本结果只证明「后端发布 → SSE 传输」在本机回环下通畅；真实摄像头采集、YOLO 推理与浏览器渲染延迟需在真机上另测（见第 7 节）。

### 6.2 并发与限流

| 场景 | 执行方式 | 结果 |
|---|---|---|
| 8 个 SSE 客户端同时连接 | 真实 uvicorn + 8 线程同时订阅 | 8/8 收到 `event: state`，无错误 |
| 超过连接上限 | `SSE_MAX_CLIENTS=1`，再开第二条连接 | 返回 503 + `Retry-After: 5` |
| 慢客户端不拖垮发布 | 客户端只读状态行后不再读，发布间隔 0.02 s | `/api/state.version` 持续递增，普通客户端仍能收到事件 |
| 断线重连补发 | 带 `Last-Event-ID` 重连 | 首条事件 `id` > 断点版本，且版本递增 |

说明：慢客户端由 `StateStore` 的有界订阅队列（`SSE_QUEUE_SIZE`）合并丢帧，发布循环不等待任何连接。

### 6.3 30 分钟稳定性长跑（PF-03）

- 执行日期：2026-12-07
- 命令：`python scripts/test/stability_probe.py --seconds 1800 --interval 10 --sse-every 60`
- 环境：Linux / CPU / 本机回环；`mock` 数据源；`PUSH_INTERVAL=0.5`；每 10 s 采样，每 60 s 做一次 SSE/断线重连抽检
- 说明：长跑在合并 #8 前的 `5b92335` 上执行；#8 仅调整 `assign_seats` 的 center 兜底，不涉及发布循环与 SSE 路径，本次未重复 30 分钟长跑

| 指标 | 结果 |
|---|---:|
| 运行时长 | 1800.8 s |
| 采样点 | 180 |
| RSS 起始 / 结束 | 51,100 / 57,312 kB |
| RSS 峰值 | 57,316 kB |
| RSS 全程增量 | +6,212 kB（≈ +6.1 MB） |
| 后 18 分钟增量 | ≈ +0.6 MB（56.7 → 57.3 MB，进入平台期） |
| 版本连续性 | 单调递增，无回退 |
| 发布总数增量 | 3,580 条（≈ 2 条/秒） |
| `degraded` 采样 | 0 |
| SSE 抽检 | 30 / 30 通过 |
| 断线重连抽检 | 30 / 30 通过 |
| 服务端发布延迟 p95 最大值 | 1.284 ms |

结论：30 分钟内发布循环、版本号、SSE 推送与断线补发均正常；RSS 在启动后前约 10 分钟上升约 5.7 MB，随后 20 分钟基本持平（±0.6 MB），未观察到持续增长。`mock` 数据源不包含 YOLO/OpenCV 的模型与帧缓冲，真实视觉链路的长时间内存仍需在答辩机器上复测。

## 7. 未覆盖 / 待补

| 项 | 原因 | 责任 |
|---|---|---|
| 真实食堂画面下的检测精度 | 当前 `data/raw` 为空 | 成员2/3/4 |
| YOLO mAP / MOTA | 需要标注集和训练环境 | 成员2/4 |
| 前端视觉与交互 | 需要浏览器人工走查 | 成员6 |
| 多摄像头并发 | 当前单机单路为主 | 成员5/成员7 林诗涵 |
| 真实视觉链路长时间内存 | `mock` 已完成 30 分钟长跑；YOLO/OpenCV 需答辩机器复测 | 成员7 林诗涵 |
| 真机部署 | 需要答辩机器/摄像头 | 成员7 林诗涵 |

## 8. 风险与建议

1. **不要把 mock 结果写成真实精度**。报告中要区分“系统联调通过”和“真实场景准确率”。
2. **CORS 当前为 `*` 且接口无鉴权**，只适合内网/演示；部署文档已标注。
3. **vision 降级语义**：缺 YOLO 时仍显示 `source=vision`，但内部是 MockDetector；演示时要说明，避免误解。
4. **答辩兜底**：提前录屏 + `SEAT_SOURCE=mock`。

## 9. 复现命令

```bash
pip install -r tests/requirements-dev.txt
bash scripts/test/run_all.sh

# 或分步执行
python -m pytest -c tests/pytest.ini tests
python -m pytest -c tests/pytest.ini backend/tests
python tests/smoke.py
python scripts/check_env.py
python scripts/data/validate_config.py

# 服务已启动时，测端到端延迟
python -m backend.tools.latency_probe --seconds 10 --json
```
