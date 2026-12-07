# 后端运行手册（成员5 · 后端服务）

> 谁负责什么：`backend/` 归成员5；`vision/` 是成员2/3，`frontend/` 是成员6，
> `tests/`、`scripts/`、`docs/` 是成员7，`docs/api.md`、`README.md` 是成员1。
> 本手册只描述后端怎么起、怎么配、坏了怎么查。

## 1. 30 秒启动

```powershell
# 模拟数据，本机 8000 端口（不需要摄像头/显卡/模型）
python -m backend

# 读视觉进程写出的 data/state.json（视觉与后端并行开发）
python -m backend --source file

# 直接接摄像头 / 视频 / RTSP（需要 opencv，YOLO 还需 ultralytics）
python -m backend --source vision --video 0 --detector yolo
python -m backend --source vision --video rtsp://10.0.0.2/live --detector yolo

# 大屏要让同网段平板访问
python -m backend --host 0.0.0.0 --port 8080
```

等价的手写方式（老命令仍然可用）：

```powershell
$env:PYTHONPATH = "D:\项目\EmptySeatNavigation"
$env:SEAT_SOURCE = "mock"
python -m uvicorn backend.app.main:app --port 8000
```

参数优先级：**命令行 > 环境变量 > 默认值**（`--source/--video/--detector/--fps/
--host/--port/--log-level/--sse-max-clients` 会写回环境变量再统一读取）。

## 2. 配置项全表

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `SEAT_SOURCE` | `mock` | `mock` / `file` / `vision` |
| `SEAT_CONFIG` | `config/seats.json` | 座位布局（画面尺寸 + 多边形） |
| `STATE_FILE` | `data/state.json` | file 模式读的状态文件 |
| `CAMERA_ID` | `canteen-01` | 写进快照的相机标识 |
| `PUSH_INTERVAL` | `0.5` | 发布周期（秒），越小越实时、越费 CPU |
| `VIDEO_SOURCE` | `0` | 摄像头序号 / 视频路径 / RTSP 地址 |
| `VIDEO_BACKEND` | `auto` | `auto`/`ffmpeg`/`gstreamer`/`dshow`/`msmf` |
| `VIDEO_LOOP` | `1` | 本地视频播完是否循环（RTSP 忽略） |
| `VIDEO_OPEN_TIMEOUT_MS` | `8000` | 打开超时（FFMPEG 生效，防 RTSP 卡死线程） |
| `VIDEO_READ_TIMEOUT_MS` | `8000` | 读帧超时 |
| `VIDEO_BUFFER_SIZE` | `2` | 采集缓冲，越小延迟越低、越容易丢帧 |
| `VISION_FPS` | `5` | 推理帧率（0.2~30） |
| `VISION_DETECTOR` | `auto` | `auto`/`mock`/`yolo`；`auto` 没装 ultralytics 时退回 mock，**并标 `degraded=true`**（不假装在推理） |
| `VISION_MODEL` | `yolov8n.pt` | YOLO 权重 |
| `VISION_STALE_AFTER` | `5` | 多久没新帧判定为断流（秒） |
| `VISION_RESTART_BACKOFF` | `1` | 崩溃重启的初始退避（秒），之后翻倍 |
| `VISION_BACKOFF_MAX` | `30` | 退避上限 |
| `FILE_STALE_AFTER` | `5` | `state.json` 多久不更新判定过期 |
| `ALLOW_MOCK_FALLBACK` | `1` | vision 初始化失败时是否降级 mock（`0` 则直接启动失败） |
| `HISTORY_SIZE` | `600` | 历史快照环形缓冲条数（SSE 补发 / `/api/history`） |
| `SSE_HEARTBEAT` | `15` | SSE 心跳间隔（秒） |
| `SSE_RETRY_MS` | `3000` | 告诉浏览器的重连间隔 |
| `SSE_MAX_CLIENTS` | `64` | SSE 并发上限，超了返回 503 |
| `SSE_QUEUE_SIZE` | `8` | 单连接缓冲条数，满则丢最旧（合并推送） |
| `SSE_REPLAY_MAX` | `20` | `Last-Event-ID` 补发上限 |
| `METRICS_WINDOW` | `120` | 延迟/间隔滑动窗口（秒） |
| `CORS_ORIGINS` | `*` | 逗号分隔的白名单 |
| `HOST` / `PORT` | `127.0.0.1` / `8000` | 监听地址 |
| `LOG_LEVEL` | `INFO` | 日志级别 |

配置写错**不会让服务起不来**：非法值回退默认值，并在启动日志里打
`config fallback: ...` 一行（同时出现在 `/api/metrics` 的 `config.errors`）。

## 3. 推荐拓扑

```
【答辩/演示】一条命令，什么都自带
  python -m backend                      # mock

【并行开发】两个进程，用文件当 IPC 契约（视觉挂了不拖死 API）
  终端A: python vision/run_video.py --video data/raw/demo.mp4 --fps 5
  终端B: python -m backend --source file

【真实摄像头】一个进程，视觉线程 + 看门狗（崩溃自动重启、断流自动重连）
  python -m backend --source vision --video rtsp://... --detector yolo
```

三种模式都会在 `/api/health` 里如实报告：`source` 是当前模式，`degraded`
表示「还在推，但数据不可信」（例如没有 opencv，视觉线程退回 mock）。

另外两条「不骗人」的约定（PR #7 评审后补）：

- **凭据脱敏**：`VIDEO_SOURCE` 里的 `user:pass` 在启动日志、`/api/metrics`、
  `/api/source` 一律打码成 `rtsp://***@host/path`（统一实现在 `backend/app/redact.py`），
  现场贴日志/截图排查不会把摄像头密码带出去。
- **首帧超时**：进程起来了但一帧都没收到（`/api/source` 里 `waitingFirstFrame=true`），
  超过 `VISION_STALE_AFTER` 同样判 `stale`，`/api/health` 变 `degraded=true`——
  不会出现「摄像头根本没画面，大屏却显示实时已连接」。

## 4. 出问题先看哪里

| 症状 | 先看 | 常见原因 |
|---|---|---|
| 页面不刷新 | `curl /api/health` 的 `snapshotAgeMs`、`version` | 发布循环停了（看日志 `publish loop error`） |
| 大屏数字不动但"实时已连接" | `/api/source` → `detail.status` | `stale`：视觉进程挂了 / 文件没更新 |
| 一直显示模拟数据 | `/api/source` → `detail.simulated` / `fallbackReason` | 没装 opencv、YOLO 权重下载失败、vision 初始化抛异常 |
| 画面卡在几十秒前 | `/api/source` → `detail.capture.reconnects` / `lastError` | RTSP 断流，正在指数退避重连 |
| 延迟大 | `python -m backend.tools.latency_probe` | `VIDEO_BUFFER_SIZE` 太大、`PUSH_INTERVAL` 太大、FPS 太低 |
| 多人同时开大屏后浏览器报错 | `/api/metrics` → `sse.limiter.rejected` | 超过 `SSE_MAX_CLIENTS`，调大或限制刷新 |
| 502/504（挂了 nginx） | 响应头 `X-Accel-Buffering: no` 是否透传 | 反代缓冲了 SSE，需关闭缓冲 |

一键自查：

```powershell
curl http://127.0.0.1:8000/api/health
curl http://127.0.0.1:8000/api/source
curl http://127.0.0.1:8000/api/metrics
```

## 5. 延迟怎么量（答辩用的数字）

**服务端**（不含网络，`ts` → 发布）：

```text
GET /api/metrics → windows.publish_latency_ms
```

**端到端**（画面时刻 → 客户端收到）：

```powershell
python -m backend.tools.latency_probe --url http://127.0.0.1:8000 --seconds 30
# 采样 30.0s，收到 60 条状态（心跳 0 次）
# 端到端延迟 ms：p50=1.0 p95=1.4 max=1.6 (n=60)
# 推送间隔 ms：p50=509.0 p95=515.9 max=516.1
```

口径说明（写报告时照抄，别混）：

- `e2e_ms` = 客户端收到时间 − 快照 `ts`，**含**视觉侧 `1/fps` 的采样间隔，
  所以它天然不小于 `1/fps`；5 FPS 时下限约 200 ms。
- 本机 mock 模式实测 p50 约 1 ms（模拟器 `ts` 就是当前时刻，只验证链路不自旋）；
  vision/file 模式实测 p50 在 100~600 ms 区间，主要来自采样间隔与发布周期。
- 这些数字是**本机回环**，不包含 WiFi/教室网络；答辩时若走无线，务必现场重测。

## 6. 测试

```bash
# 一键：pytest(tests) + pytest(backend/tests) + 冒烟
bash scripts/test/run_all.sh

# 等价分步
python -m pytest -c tests/pytest.ini tests
python -m pytest -c tests/pytest.ini backend/tests
python tests/smoke.py
```

> 成员7 的用例是 pytest 函数，`unittest discover` 不会收集它们，请统一用上面的 pytest 命令。

`backend/tests` 里的接口测试用 FastAPI `TestClient`；SSE 的 HTTP 行为由
`test_server.py` 起真实 uvicorn 验证——因为 `TestClient` 会把响应体读完整才返回，
无限推送的 SSE 在它里面必然挂住（这个坑已写进测试文件注释）。

## 7. 已知限制

- 进程内推理仍与 API 共享 GIL：YOLO 推理会占 CPU，极端情况影响 SSE 心跳；
  追求稳定请用「vision 进程 + `SEAT_SOURCE=file`」拓扑。
- 历史缓冲在内存里，进程重启即清空（`HISTORY_SIZE` 条，默认约 5 分钟）。
- SSE 只推「当前状态」，不做增量 diff；座位多（48）时单条 JSON 约 4~6 KB，
  1 万座位级别需要改增量协议（超出本项目范围）。
- `SSE_MAX_CLIENTS` 是进程级限制，多 worker 部署时需按 worker 数折算。
