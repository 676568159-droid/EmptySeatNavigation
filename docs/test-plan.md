# 测试计划

- 负责人：成员7 林诗涵
- 版本：v0.1
- 基线：`57f6327`（含成员2 的检测/跟踪提交）
- 状态：执行中

## 1. 目的

验证食堂空位系统在**没有 GPU**的条件下，仍然满足：

1. 数据契约稳定：`/api/config`、`/api/state`、`/api/stats` 字段一致。
2. 三种数据源可切换：`mock`、`file`、`vision`。
3. 异常场景不拖垮服务：断流、坏 JSON、缺模型、端口占用。
4. 交付物可复现：换机器能部署，答辩现场有 mock 兜底。

## 2. 测试对象

| 层 | 目录 | 重点 |
|---|---|---|
| 视觉逻辑 | `vision/` | 座位映射、状态机、IoU 跟踪、Mock 检测器 |
| 服务层 | `backend/` | 快照组装、状态仓库、数据源、REST、SSE |
| 展示层 | `frontend/` | 静态资源可访问、页面可打开 |
| 脚本 | `scripts/` | 环境检查、启动、假 RTSP、配置校验 |
| 文档 | `docs/` | 契约、部署、合规、演示材料 |

## 3. 不在本计划范围

- 真实食堂画面下的 YOLO 精度（由成员2/3/4 负责，需要真实视频和标注）。
- 模型训练、mAP/MOTA 评测。
- 多摄像头大规模并发和长期稳定性（当前只做单机验证）。
- 前端像素级视觉走查（由成员6 负责）。

## 4. 环境矩阵

| 维度 | 取值 |
|---|---|
| 操作系统 | Linux（自动化）、Windows 10/11（答辩机器） |
| Python | 3.11 / 3.12 推荐；3.13+ 仅后端可用，视觉依赖可能不兼容 |
| 数据源 | `mock` / `file` / `vision` |
| 浏览器 | Chrome / Edge，1920×1080 与 4K 大屏 |
| 硬件 | CPU 即可；`vision` 模式可选 GPU |
| 依赖 | 后端：fastapi、uvicorn；测试：pytest、httpx |

## 5. 测试数据

| 数据 | 来源 | 用途 |
|---|---|---|
| 4 座位小型布局 | `tests/conftest.py` | 单元/集成测试，避免依赖 48 座位配置 |
| `config/seats.json` | 仓库现有 48 座位 | 启动验证、配置校验 |
| 临时 `state.json` | 测试生成 | file 数据源、坏文件容错 |
| 真实视频 | 成员4 提供，当前为空 | `vision` 模式验收 |
| 假 RTSP | `scripts/replay/start_fake_rtsp.sh` | 无摄像头时联调 |

## 6. 用例设计

### 6.1 单元测试

| ID | 模块 | 用例 | 预期 |
|---|---|---|---|
| UT-SM-01 | seat_mapping | 点落在多边形内 | 返回 True |
| UT-SM-02 | seat_mapping | 点落在多边形外/点数不足 | 返回 False |
| UT-SM-03 | seat_mapping | 点在走道但距座位中心小于阈值 | 兜底分配到最近座位 |
| UT-SM-04 | seat_mapping | 超出最近邻阈值 | 不分配 |
| UT-SM-05 | seat_mapping | 多人落在同一座位 | 返回多个 track_id |
| UT-ST-01 | state_machine | 连续 3 帧看到人 | 第 3 帧变为占用 |
| UT-ST-02 | state_machine | 连续 3 帧看不到人 | 第 3 帧变为空位，置信度归零 |
| UT-ST-03 | state_machine | 检测来回闪烁 | 状态不切换 |
| UT-TR-01 | tracker | IoU 相同/不相交 | 1.0 / 0.0 |
| UT-TR-02 | tracker | 目标轻微移动 | 保持原 ID |
| UT-TR-03 | tracker | 丢失超过阈值 | 删除轨迹，新目标拿新 ID |
| UT-SN-01 | snapshot | 正常组装 | total/occupied/free/rate 一致 |
| UT-SN-02 | snapshot | 未知座位 | 按空位处理，不进入结果 |
| UT-SO-01 | sources | file 文件不存在/未变化/坏 JSON/错误结构 | 返回 None，不抛异常 |
| UT-SO-02 | sources | vision 初始化失败 | 降级为 mock |
| UT-DT-01 | detector | `Detection.foot/center` | 坐标计算正确 |
| UT-DT-02 | detector | MockDetector 固定 seed | 结果可复现 |
| UT-SM-06 | simulator | tick 返回契约 | 统计一致 |

### 6.2 集成测试

| ID | 用例 | 预期 |
|---|---|---|
| IT-API-01 | `/api/health` | 200，source/座位数正确 |
| IT-API-02 | `/api/config` + `/api/state` | 座位 ID 集合一致，统计一致 |
| IT-API-03 | `/api/stats` | 与 `/api/state.stats` 相同 |
| IT-API-04 | 连续读取 `/api/state` | version 单调递增 |
| IT-API-05 | 静态资源 | `/`、`/static/app.js`、`/healthz` 可访问 |
| IT-FILE-01 | 写入合法 `state.json` | 页面状态随文件更新 |
| IT-FILE-02 | 写入坏 JSON | 服务保持可用，保留上一个快照 |
| IT-SSE-01 | 连接 `/api/stream` | 第一事件为 `event: state` |
| IT-M2-01 | 成员2 跟踪回归 | 近距离/短暂遮挡下 ID 稳定 |

### 6.3 异常与降级

| ID | 场景 | 预期 |
|---|---|---|
| EX-01 | `config/seats.json` 不存在 | 启动失败并给出明确路径 |
| EX-02 | `SEAT_SOURCE=vision` 但缺 ultralytics | 使用 MockDetector 或降级 mock，不影响启动 |
| EX-03 | 端口被占用 | 启动失败并提示换端口 |
| EX-04 | `data/state.json` 半写入 | 原子替换或容错，不返回半个 JSON |
| EX-05 | SSE 客户端断开 | 服务端循环退出，不泄漏连接 |

### 6.4 性能与稳定性（待补）

| ID | 指标 | 目标 |
|---|---|---|
| PF-01 | `/api/state` 响应时间 | 本机 P95 < 200ms |
| PF-02 | 后台发布间隔 | 默认 0.5s，误差可接受 |
| PF-03 | 连续运行 30 分钟 | 内存无持续增长 |
| PF-04 | 4 路并发（vision） | 记录 CPU/GPU/延迟，不设硬指标 |

执行方式：PF-01/02 见 `docs/test-report.md` 6.1；PF-03 用 `python scripts/test/stability_probe.py --seconds 1800`，结果见 6.3；PF-04 的多客户端/限流部分见 6.2，真实 4 路 vision 并发仍需在答辩机器上补测。

## 7. 缺陷分级

| 级别 | 定义 | 处理 |
|---|---|---|
| P0 | 服务起不来、数据契约错、接口 500 | 立即修复，阻塞发版 |
| P1 | 核心功能错误、坏文件导致崩溃 | 当轮修复 |
| P2 | 边界场景异常、提示不清 | 计划修复 |
| P3 | 文案、日志、文档问题 | 可延后 |

## 8. 进入 / 退出准则

**进入测试**：
- 后端依赖可安装，`config/seats.json` 可读取。
- `tests/smoke.py` 能跑通。

**退出测试**：
- `pytest` 全部通过，P0/P1 缺陷清零。
- `scripts/check_env.py` 必需项通过。
- `scripts/demo/preflight_check.sh` 全部通过。
- 测试报告和已知限制已更新。

## 9. 执行方式

```bash
pip install -r tests/requirements-dev.txt
python -m pytest -c tests/pytest.ini tests
python tests/smoke.py
python scripts/check_env.py
python scripts/data/validate_config.py
```

## 10. 交付物

- `tests/` 自动化测试与说明。
- `docs/test-report.md` 测试报告。
- `scripts/check_env.py`、`scripts/demo/preflight_check.sh`。
- 缺陷清单与已知限制（合并进测试报告）。
