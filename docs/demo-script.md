# 演示脚本

- 负责人：成员7 林诗涵（流程/兜底），成员6（页面操作）
- 目标：5 分钟内讲清“问题 → 方案 → 效果 → 指标 → 合规”
- 原则：**永远先准备 mock 兜底和录屏**

## 1. 演示前 10 分钟

```bash
python scripts/check_env.py
python scripts/data/validate_config.py
SEAT_SOURCE=mock scripts/run.sh
BASE=http://127.0.0.1:8000 scripts/demo/preflight_check.sh
```

检查：

- [ ] 浏览器打开 `http://127.0.0.1:8000`，座位图正常刷新。
- [ ] 按 `F` 全屏，分辨率适配投影。
- [ ] 备用终端已 `cd` 到项目根目录。
- [ ] 录屏文件已准备，能离线播放。
- [ ] 如果演示 vision，假 RTSP 已启动并验证。

## 2. 演示流程（5 分钟）

| 时间 | 内容 | 操作 | 讲解人 |
|---|---|---|---|
| 0:00–0:40 | 问题 | 展示食堂找座位的痛点 | 成员1 |
| 0:40–1:30 | 方案 | 架构图：摄像头 → 检测 → 映射 → 防抖 → 大屏 | 成员1 |
| 1:30–2:30 | mock 演示 | 打开大屏，展示实时刷新、分区统计、全屏 | 成员6 |
| 2:30–3:30 | file/vision 演示 | 切到预录状态或假 RTSP，展示真实数据链路 | 成员6/成员7 林诗涵 |
| 3:30–4:20 | 指标 | 测试报告：契约、异常、延迟；说明模拟/真实边界 | 成员7 林诗涵 |
| 4:20–5:00 | 合规与总结 | 不存视频、不做人脸、mock 兜底 | 成员7 林诗涵/成员1 |

## 3. 三条演示路径

### 路径 A：mock（最稳）

```bash
SEAT_SOURCE=mock scripts/run.sh
```

讲解点：不需要摄像头和模型，前后端契约完整，答辩兜底。

### 路径 B：file（预录状态）

```bash
python vision/run_video.py --mock --fps 5
SEAT_SOURCE=file scripts/run.sh
```

讲解点：视觉进程与后端解耦，视觉组掉链子也不影响展示。

### 路径 C：vision + 假 RTSP（有条件时）

```bash
scripts/replay/start_fake_rtsp.sh
SEAT_SOURCE=vision VIDEO_SOURCE=rtsp://127.0.0.1:8554/cam_01 scripts/run.sh
```

讲解点：真实检测 → 跟踪 → 座位映射 → 状态机。

## 4. 故障兜底

| 故障 | 处理 |
|---|---|
| 摄像头/RTSP 打不开 | 立即切 `SEAT_SOURCE=mock`，播放录屏 |
| 模型报错 | 切 `file` 模式，用预录 `state.json` |
| 端口被占用 | `PORT=8001 scripts/run.sh` |
| 浏览器白屏 | 刷新；检查 `/api/health`；换 Chrome |
| 网络断开 | 本地 mock 不受影响 |
| 时间不够 | 只演示 mock + 架构图 + 测试报告 |

## 5. 讲解口径

- “我们输出的是空位分布，不是人脸识别。”
- “当前演示使用模拟/录播数据，真实食堂精度需要后续实测。”
- “防抖状态机是我们在基础检测之上的小改进。”
- “系统有 mock 兜底，现场不会因为摄像头问题演示不了。”

## 6. 演示后

- [ ] 停止服务，释放端口。
- [ ] 保存演示截图和录屏。
- [ ] 把现场问题记进 `docs/test-report.md` 的“遗留风险”。
