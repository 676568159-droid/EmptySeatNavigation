# 部署手册

- 负责人：成员7 林诗涵
- 适用版本：`57f6327`
- 目标：在没有摄像头的机器上也能启动；有摄像头时能切到 `vision` 模式。

## 1. 运行模式

| 模式 | `SEAT_SOURCE` | 依赖 | 用途 |
|---|---|---|---|
| 模拟 | `mock` | 仅后端 | 默认、答辩兜底、前端联调 |
| 文件 | `file` | 仅后端 + 视觉进程写文件 | 视觉/后端并行开发 |
| 摄像 | `vision` | opencv、ultralytics | 真实摄像头/视频，一体化演示 |

> `mock` 永远可用。答辩现场算法异常时，直接切回 `mock`。

## 2. 环境要求

| 项 | 要求 |
|---|---|
| Python | 后端 3.11+；视觉建议 3.11/3.12 |
| 依赖 | `backend/requirements.txt`；视觉额外 `vision/requirements-vision.txt` |
| 端口 | 8000（Web）、8554（假 RTSP，可选） |
| 浏览器 | Chrome / Edge |
| 系统 | Windows 10/11、Linux、macOS |

## 3. 目录与端口

```text
backend/        FastAPI 服务
frontend/       零构建前端（HTML/CSS/Canvas）
vision/         检测、跟踪、映射、状态机
config/seats.json
data/state.json  file 模式的运行产物
scripts/        启动、检查、回放、校验
docs/           契约、计划、测试、合规
```

## 4. 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `SEAT_SOURCE` | `mock` | `mock` / `file` / `vision` |
| `SEAT_CONFIG` | `config/seats.json` | 座位布局 |
| `STATE_FILE` | `data/state.json` | file 模式读取的状态文件 |
| `CAMERA_ID` | `canteen-01` | 快照里的摄像头 ID |
| `PUSH_INTERVAL` | `0.5` | 后端发布间隔（秒） |
| `VIDEO_SOURCE` | `0` | 摄像头索引或 RTSP/视频路径 |
| `VISION_FPS` | `5` | 视觉流水线帧率 |
| `VENV_DIR` | `<repo>/.venv` | 虚拟环境目录（脚本使用） |
| `PORT` | `8000` | 启动脚本端口（`run.sh`） |

> 配置在进程启动时读取，改完环境变量要重启服务。

## 5. Linux / macOS 部署

```bash
# 1) 准备（默认只装后端）
scripts/setup.sh

# 2) 启动 mock
scripts/run.sh

# 3) 需要视觉时
scripts/setup.sh --vision
SEAT_SOURCE=vision VIDEO_SOURCE=0 scripts/run.sh

# 4) 换端口
PORT=8001 scripts/run.sh
```

浏览器打开 `http://127.0.0.1:8000`。

## 6. Windows 部署

```powershell
# 1) 准备
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1

# 2) 启动 mock
powershell -ExecutionPolicy Bypass -File .\scripts\run.ps1

# 3) 需要视觉时
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1 -Vision
powershell -ExecutionPolicy Bypass -File .\scripts\run.ps1 -Source vision
```

脚本优先使用 `VENV_DIR`，兼容旧的 `D:\venvs\EmptySeatNavigation`，默认安装到项目下 `.venv`。

## 7. file 模式（推荐联调）

终端 A：视觉进程持续写状态文件。

```bash
# 不需要视频，验证链路
python vision/run_video.py --mock --fps 5

# 有视频时
python vision/run_video.py --video data/raw/demo.mp4 --fps 5
```

终端 B：后端读取 `data/state.json`。

```bash
SEAT_SOURCE=file scripts/run.sh
```

Windows：

```powershell
$env:SEAT_SOURCE = "file"
powershell -ExecutionPolicy Bypass -File .\scripts\run.ps1 -Source file
```

## 8. vision 模式

```bash
scripts/setup.sh --vision
SEAT_SOURCE=vision VIDEO_SOURCE=0 VISION_FPS=5 scripts/run.sh
```

- `VIDEO_SOURCE=0` 表示本机默认摄像头；也可以传视频路径或 RTSP。
- 没有 YOLO 权重时，内部会退回 `MockDetector`；此时 `source` 仍显示 `vision`，演示时要说明。
- 真实 RTSP 需要摄像头支持，且机器能访问摄像头网段。

## 9. 没有摄像头：假 RTSP

需要先安装 [MediaMTX](https://github.com/bluenviron/mediamtx) 和 FFmpeg。

```bash
# 1) 把演示视频放到 data/raw/demo.mp4
scripts/replay/start_fake_rtsp.sh

# 2) 另开终端，按提示启动
SEAT_SOURCE=vision VIDEO_SOURCE=rtsp://127.0.0.1:8554/cam_01 scripts/run.sh

# 3) 停止
scripts/replay/stop_fake_rtsp.sh
```

注意：`-c copy` 要求视频编码能被 RTSP 直接封装；如果推流失败，先转成 H.264 MP4。

## 10. 部署后验证

```bash
python scripts/check_env.py
python scripts/data/validate_config.py
BASE=http://127.0.0.1:8000 scripts/demo/preflight_check.sh
```

手工检查：

1. `/healthz` 返回 `{"status":"ok"}`。
2. `/api/health` 的 `source` 与预期一致。
3. 首页能打开，座位图正常刷新。
4. 断网/断流后页面不白屏，仍显示最近状态。

## 11. 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| `venv not found` | 没执行 setup | 先跑 `scripts/setup.sh` / `setup.ps1` |
| PowerShell 禁止运行脚本 | 执行策略 | 加 `-ExecutionPolicy Bypass` |
| `seat config not found` | 配置缺失/路径错 | 运行 `python tools/gen_seats.py` 或检查 `SEAT_CONFIG` |
| `ultralytics not installed` | 没装视觉依赖 | `scripts/setup.sh --vision`，或改用 `mock/file` |
| 端口被占用 | 8000 已有服务 | `PORT=8001 scripts/run.sh` |
| 摄像头打不开 | 索引/权限/网络 | 先用假 RTSP 或 `file` 模式 |
| 页面不刷新 | SSE 被代理缓冲 | 检查反向代理，保留 `/api/stream` 长连接 |

## 12. 安全与限制

- 服务默认绑定 `127.0.0.1`，不要直接暴露公网。
- 后端 CORS 为 `*` 且无鉴权，仅适合课程演示/内网。
- RTSP 账号密码不要写进 Git，使用环境变量。
- `scripts/check_env.py` 和视觉日志会把 `rtsp://user:pass@host` 脱敏为 `rtsp://***@host`，但不要把带凭据的完整 URL 贴到公开文档或截图里。
- 不建议保存原始视频；合规要求见 `docs/compliance.md`。

## 13. 答辩机器清单

- [ ] 仓库拷贝完整，`.venv` 已装后端依赖。
- [ ] `SEAT_SOURCE=mock` 能启动并显示座位图。
- [ ] 准备一段录屏，防止现场网络/摄像头故障。
- [ ] 浏览器全屏（F），分辨率适配大屏。
- [ ] 备用端口、备用视频、充电器。
