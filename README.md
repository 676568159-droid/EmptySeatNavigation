# EmptySeatNavigation · 食堂空位实时导航

基于食堂监控画面，实时识别每个座位是否有人，并在网页/大屏上显示**空位分布**，帮同学少走冤枉路。

> 课程项目：人工智能创新设计 —— 用 AI 解决"找座位"这个身边小问题。

---

## 现在有什么

- **可运行的前后端骨架**：开箱即用，不需要摄像头、不需要显卡、不需要模型。
- **统一数据契约**：后端与视觉解耦，三个人可以同时开发互不阻塞。
- **三种数据源**：内置模拟器 / 视觉进程写文件 / 进程内直接推理。
- **座位标注工具**：上传一张食堂截图，点一点就能导出座位布局。
- **实时大屏**：SSE 推送 + Canvas 座位图，按 F 全屏。

## 快速开始

```powershell
# 1) 一次性准备（在 D 盘建虚拟环境，安装 FastAPI）
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1

# 2) 启动（默认模拟数据）
powershell -ExecutionPolicy Bypass -File .\scripts\run.ps1
```

浏览器打开 **http://127.0.0.1:8000** 就能看到实时座位图。

> 手动方式：
> ```powershell
> $env:PYTHONPATH = "D:\项目\EmptySeatNavigation"
> D:\venvs\EmptySeatNavigation\Scripts\python.exe -m uvicorn backend.app.main:app --reload --port 8000
> ```

## 目录结构

```text
EmptySeatNavigation/
├── backend/                 # FastAPI 后端（轻量依赖）
│   ├── app/
│   │   ├── main.py          # 应用入口 + 后台发布循环
│   │   ├── routes.py        # REST + SSE
│   │   ├── sources.py       # mock / file / vision 三种数据源
│   │   ├── snapshot.py      # 数据契约组装
│   │   ├── simulator.py     # 演示用模拟器
│   │   └── store.py         # 快照仓库 + 版本号
│   └── requirements.txt
├── vision/                  # 视觉流水线（重依赖，单独环境）
│   ├── detector.py          # MockDetector / YoloDetector
│   ├── tracker.py           # 极简 IoU 跟踪（可换 ByteTrack）
│   ├── seat_mapping.py      # 落脚点 → 座位多边形
│   ├── state_machine.py     # 滞回防抖状态机
│   ├── pipeline.py          # 单帧处理 + 实时线程
│   └── run_video.py         # 离线跑视频，写 state.json
├── frontend/                # 零构建前端（HTML + CSS + Canvas）
│   ├── index.html
│   ├── styles.css
│   └── app.js
├── config/seats.json        # 座位布局（画面尺寸 + 多边形）
├── tools/
│   ├── gen_seats.py         # 生成透视网格座位
│   └── seat_annotator.html  # 手工标注座位（浏览器打开）
├── scripts/                 # Windows 一键脚本
├── tests/smoke.py           # 冒烟测试（真实起服务）
└── docs/                    # 架构 / 接口 / 计划 / 分工
```

## 三种运行模式

| 模式 | 命令 | 用途 |
|---|---|---|
| mock（默认） | `run.ps1 -Source mock` | 前端 / 后端开发、答辩演示兜底 |
| file | `run.ps1 -Source file` + `python vision/run_video.py --video ...` | 视觉组与后端组并行开发 |
| vision | `run.ps1 -Source vision` | 直接接摄像头 / 视频，进程内推理 |

### 离线跑一段视频

```powershell
# 先准备视觉环境（建议 Python 3.11/3.12）
python -m venv D:\venvs\EmptySeatVision
D:\venvs\EmptySeatVision\Scripts\pip install -r vision\requirements-vision.txt

# 跑视频，持续输出 data/state.json
D:\venvs\EmptySeatVision\Scripts\python vision\run_video.py --video data\raw\demo.mp4 --fps 5

# 另一个终端起后端（读文件）
powershell -ExecutionPolicy Bypass -File .\scripts\run.ps1 -Source file
```

## 座位布局怎么来

1. 截一张食堂摄像头的画面（或用手机拍）。
2. 浏览器打开 `tools/seat_annotator.html`。
3. 载入画面 → 左键点座位中心（可调尺寸/区号）→ 导出 `seats.json`。
4. 覆盖 `config/seats.json`，刷新页面。

> 没有真实画面时，先用 `python tools/gen_seats.py` 生成 48 个透视网格座位。

## 数据契约（一分钟版）

```json
{
  "ts": 1764384000.12,
  "version": 42,
  "cameraId": "canteen-01",
  "source": "mock",
  "stats": { "total": 48, "occupied": 21, "free": 27, "occupancyRate": 0.4375 },
  "seats": [
    { "id": "A1", "occupied": false, "confidence": 0.0, "since": 1764383998.0, "personId": null }
  ]
}
```

完整说明见 [docs/api.md](docs/api.md)。

## 测试

```powershell
D:\venvs\EmptySeatNavigation\Scripts\python.exe tests\smoke.py
```

## 团队

7 人分工见 [docs/team-roles.md](docs/team-roles.md)，6 周计划见 [docs/roadmap.md](docs/roadmap.md)，架构见 [docs/architecture.md](docs/architecture.md)。

## 隐私说明

系统只输出"某座位是否有人"的布尔值，**不保存画面、不保存人脸、不做身份识别**。展示端用色块代替实景，摄像头原始画面仅在本机内存中处理。
