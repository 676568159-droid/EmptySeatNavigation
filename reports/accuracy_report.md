# 食堂空位监控 · 视觉算法 B 准确率报告

> 生成时间：2026-12-04 16:15（本地时区）  
> 报告版本：v1.0 ｜ 场景：48 个座位、900 s、2.0 FPS  
> 数据：**可复现合成基准**（透视投影 + 脚点噪声 + 漏检 + 遮挡 + 行人误检），不是现场实测精度。现场验收方法见第 7 节。

## 0. 结论摘要

- 在本次合成基准中，默认档（0.8 s 入座确认 / 2.0 s 离座确认）的逐座位状态准确率为 **99.19%**（95% CI 99.13% ~ 99.25%），占用 F1 为 **0.994**。
- 与逐帧原始结果相比，默认档把状态切换次数从 **6247** 降到 **209**，误切换从 **6131** 降到 **99**。
- 匹配阶段：真座位检测的映射召回率为 **99.86%**，映射精确率为 **98.78%**；平均脚点距离 **0.003 m**。
- 标定：无噪声时全点重投影误差约 **0.00 mm**；2 px 标注噪声下约 **26.41 mm**；加入 1 个 30 px 粗差后的粗差剔除率为 **100.00%**。
- 默认档平均响应延迟：入座 **1.08 s**，离座 **2.50 s**。若前端更在意实时性，可切换快速档；若现场误检多，可切换稳定档。

## 1. 范围与接口

算法 B 的输入是算法 A 的逐帧人体检测（bbox、track_id、置信度，可选脚点），输出是每个座位的三态结果：

| 状态 | 含义 | 前端展示 |
| --- | --- | --- |
| `occupied` | 该座位有人 | 红/灰，不可选 |
| `empty` | 该座位空 | 绿，可选 |
| `unknown` | 启动、断流或证据不足 | 灰，不参与空位统计 |

一个典型的输出帧：

```json
{
  "timestamp": 1720000000.0,
  "summary": {"total": 48, "occupied": 21, "empty": 25, "unknown": 2, "occupancy_rate": 0.4565},
  "seats": [
    {"seat_id": "T01-A1", "state": "occupied", "confidence": 0.97, "track_id": "P00-0"}
  ],
  "events": [
    {"type": "seat_vacated", "seat_id": "T03-B2", "previous": "occupied", "current": "empty"}
  ]
}
```

`vision/seat_pipeline.py::SeatOccupancyPipeline` 已把「匹配 → 防抖 → 快照/事件」串好；Web 层只需要每帧调用一次 `process(detections, now=...)`，断流时调用 `tick()`。

**与现有仓库的兼容**：团队现有 `vision/pipeline.py` 使用图像像素多边形和帧计数状态机。本交付保留了两条路径：

| 路径 | 入口 | 坐标/参数 | 适用 |
| --- | --- | --- | --- |
| 兼容路径 | `vision/seat_mapping.assign_seats` + `vision/state_machine.SeatStateMachine` | 原图像素；`confirm_frames/release_frames` | 直接替换现有文件，`vision/pipeline.py` 无需修改 |
| 增强路径 | `vision/seat_mapping.SeatMatcher` + `vision/state_machine.SeatStateTracker` | 标定后的米制平面；时间/置信度防抖 | 新架构、需要 UNKNOWN/延迟指标/事件 |

兼容路径的返回结构仍是 `{seat_id: [track_id, ...]}` 与 `{seat_id: {occupied, confidence, since}}`，已用 `vision/pipeline.py + MockDetector` 实跑验证。

## 2. 算法实现

### 2.1 画面标定（`vision/seat_mapping.py`）

现场在平面图上量取至少 4 个点（推荐 6~8 个，覆盖画面四角与中心），记录其像素坐标与米制坐标，调用：

```python
calib = Calibration.from_correspondences(image_points, plan_points)
```

实现要点：

- 归一化 DLT 求单应矩阵，避免大像素坐标导致的数值病态；
- RANSAC（默认阈值 0.10 m）剔除点选粗差，内点重拟合；
- 输出 `reprojection_rmse_m`、逐点误差、内点掩码，现场可直接验收；
- 支持 `Calibration.save_json / load_json`，线上只加载标定结果。

> 现场建议：标定点尽量落在同一地平面上（地面/椅脚），不要点在桌面、餐盘或人身上；重投影 RMSE 建议 ≤ 0.08 m。相机若有位移/变焦，必须重新标定。

### 2.2 座位 ROI（`SeatMap` / `Seat`）

- 座位以平面多边形表示，默认覆盖椅面/落座脚部区域，不覆盖整张桌子；
- 支持由「桌子中心 + 长宽 + 每边座位数」批量生成，ID 形如 `T01-A1`；
- 支持 `SeatMap.save_json / load_json` 和 `roi_mask()`（Pillow 可选）；
- 匹配使用「点到多边形距离（ROI 可外扩 `roi_margin_m`）」而不是仅用中心点，容忍脚点漂移。

### 2.3 人-座位匹配（`SeatMatcher`）

1. 取人体框底边中点（或上游给出的 `foot_point`），用单应矩阵投影到平面；
2. 计算脚点到各座位 ROI 的距离，超过 `max_distance_m` 的候选直接拒绝；
3. 代价 = 距离/门限 + 置信度惩罚 − sticky 折扣；
4. 增加「不匹配」虚拟行列，用 Hungarian 求全局最优，保证先最大化匹配数、再最小化总代价；
5. 用 track_id 的上一帧座位做 sticky（TTL 3.0 s），降低相邻座位间的 ID 跳变；同一 track 多框时只保留最高置信度。

当前参数：`max_distance_m=0.55`、
`roi_margin_m=0.1`、
`confidence_penalty=0.1`、
`sticky_bonus=0.12`。

### 2.4 状态机防抖（`vision/state_machine.py` / 根目录 `state_machine.py`）

每个座位维护连续占用置信度 `score ∈ [0,1]`：

```text
score ← score + (1 - exp(-dt/τ)) · confidence · (target - score)
target = 1（本帧匹配到人）或 0（本帧未匹配到人）
```

- 双阈值滞回：`score ≥ 0.65` 才考虑占用，`score ≤ 0.35` 才考虑空闲；
- 入座需持续 `enter_hold_s=0.8` s，离座需持续 `exit_hold_s=2.0` s；
- 切换后 `min_dwell_s=1.0` s 内不反向；
- 超过 `stale_after_s=3.0` s 没有新帧 → `UNKNOWN`，避免相机断流把全馆误报为空；
- 只在状态变化时产生事件，前端可低频全量快照 + 高频增量事件。

> 兼容说明：`vision/state_machine.py` 同时保留旧版 `SeatStateMachine(seat_ids,
> confirm_frames=3, release_frames=3)`，因此现有 `vision/pipeline.py` 可以零改动
> 使用；增强路径请改用 `SeatDebouncer` + `SeatStateTracker`。两者共享同一文件，
> 不会出现两套状态定义。

## 3. 评测方法

### 3.1 场景与数据

| 项目 | 设置 |
| --- | --- |
| 平面/相机 | 14 m × 9 m，1920×1080 透视相机 |
| 座位 | 12 张 4 人桌，48 个座位 |
| 时长/帧率 | 900 s @ 2.0 FPS（1800 帧） |
| 占用过程 | 每座位独立“空置 120~320 s / 占用 260~760 s”交替 |
| 漏检 | 单帧检测概率 0.96 |
| 遮挡 | 每帧 0.006 概率进入遮挡，平均 1.4 s |
| 误检 | 每帧平均 0.75 个行人（2 FPS 下约 90 人/分钟，压力场景），45% 靠近座位 |
| 噪声 | 脚点 5.5 cm，像素 2.0 px；ID 跳变 0.01 |
| 标定 | 8 点 + 1.5 px 像素噪声，RANSAC 0.12 m |

### 3.2 指标定义

- **状态准确率**：逐座位逐帧 `(TP+TN)/(TP+FP+FN+TN)`；`UNKNOWN` 帧从分母排除，同时报告覆盖率。
- **占用精确率/召回率/F1**：以 `occupied` 为正类。
- **映射精确率**：`正确匹配 / (正确 + 错座 + 行人误占)`；**映射召回率**：`正确匹配 / 该帧可见真座位检测数`。
- **误切换**：预测状态变化在 ±3 s 内找不到同座位、同方向的真值变化。
- **响应延迟**：匹配上的预测切换时间 − 真值切换时间；负值表示提前。

## 4. 标定鲁棒性结果

| 标定噪声 σ | 试验数 | 平均内点率 | 内点 RMSE | 全点 RMSE | 座位中心误差 |
| --- | --- | --- | --- | --- | --- |
| 0 px | 15 | 100.00% | 0.0000 m | 0.0000 m | 0.0000 m |
| 1 px | 15 | 100.00% | 0.0109 m | 0.0121 m | 0.0089 m |
| 2 px | 15 | 100.00% | 0.0242 m | 0.0264 m | 0.0181 m |
| 4 px | 15 | 91.67% | 0.0378 m | 0.0574 m | 0.0428 m |
| 8 px | 15 | 72.50% | 0.0299 m | 0.1517 m | 0.1102 m |

粗差实验（2 px 噪声 + 1 个 30 px 离群点，15 次）：

| 指标 | 数值 |
| --- | --- |
| 粗差剔除率 | 100.00% |
| 内点重投影 RMSE 均值 | 0.0209 m |
| 全点重投影 RMSE 均值 | 0.0252 m |
| 座位中心误差均值 | 0.0172 m |

![标定误差](figures/calibration_rmse.svg)

结论：在 8 点标定下，1~2 px 的点选误差对应约 1~3 cm 的平面误差，足够支撑 0.5 m 级座位 ROI；4 px 以上误差开始接近 ROI 边界，建议现场控制在 2 px 内。8 px 时 RANSAC 会保留部分内点，内点 RMSE 看起来较小，但**全点 RMSE / 座位中心误差**更能反映真实标定质量，表中一并给出。RANSAC 对单个大粗差有效。

## 5. 人-座位匹配结果

| 指标 | 数值 |
| --- | --- |
| 真座位检测数 | 55604 |
| 行人/误检数 | 1357 |
| 成功匹配数 | 56211 |
| 其中正确座位 | 55528 |
| 其中错误座位 | 76 |
| 行人误占座位 | 607 |
| 映射精确率（含误检） | 98.78% |
| 映射召回率（可见真座位） | 99.86% |
| 匹配覆盖率（真座位） | 100.00% |
| 行人误占率 | 44.73% |
| 平均脚点-ROI 距离 | 0.003 m |
| 平均每帧匹配数 | 31.2 |

本场景中座位间距约 1.0 m、ROI 宽 0.5 m，门限 0.65 m（0.55 m + 0.10 m 外扩）；相邻座位候选会由全局分配和 sticky 消歧。行人误占率反映「路人脚点落入座位门限」的比例，最终还会被状态机的时间确认进一步压制。

## 6. 状态判定与防抖结果

### 6.1 逐帧指标

| 策略 | 覆盖率 | 准确率 | 精确率 | 召回率 | F1 | 误报率 | 切换/min |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 逐帧原始结果（无防抖） | 100.00% | 95.35% | 99.04% | 94.12% | 0.965 | 1.98% | 416.47 |
| 快速档 0.4 / 1.0 s | 99.85% | 99.09% | 99.73% | 98.94% | 0.993 | 0.58% | 24.73 |
| 默认档 0.8 / 2.0 s | 99.75% | 99.19% | 99.55% | 99.27% | 0.994 | 0.97% | 13.93 |
| 稳定档 1.2 / 3.0 s | 99.65% | 99.05% | 99.36% | 99.26% | 0.993 | 1.40% | 11.13 |

### 6.2 切换与延迟

| 策略 | 真值切换 | 预测切换 | 漏报 | 误切换 | 误切换/min | 误切换/座位/小时 | 入座延迟/s | 离座延迟/s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 逐帧原始结果 | 116 | 6247 | 0 | 6131 | 408.73 | 510.92 | -0.27 | -0.43 |
| 快速档 | 116 | 371 | 0 | 255 | 17.00 | 21.25 | 0.58 | 1.55 |
| 默认档 | 116 | 209 | 6 | 99 | 6.60 | 8.25 | 1.08 | 2.50 |
| 稳定档 | 116 | 167 | 57 | 108 | 7.20 | 9.00 | 1.57 | 3.00 |

- 默认档相对逐帧结果减少约 **96.7%** 的切换，误切换减少约 **98.4%**。
- 快速档延迟更低，但误切换与误报更高；稳定档更稳，但离座延迟明显增加。食堂空位场景建议默认档起步，再按现场误检率调整。
- 稳定档的 `exit_hold_s=3.0` 秒，部分切换延迟略超 ±3 秒评测容差，会被计为“漏报”；这是延迟而非方向判反，若现场选用稳定档应把评测容差放宽到 4~5 秒。默认档 2.0 秒在容差内。

### 6.3 参数敏感性

| 档位 | enter_hold_s | exit_hold_s | min_dwell_s | 准确率 | F1 | 误切换 |
| --- | --- | --- | --- | --- | --- | --- |
| fast | 0.4 | 1.0 | 0.5 | 99.09% | 0.993 | 255 |
| default | 0.8 | 2.0 | 1.0 | 99.19% | 0.994 | 99 |
| stable | 1.2 | 3.0 | 1.5 | 99.05% | 0.993 | 108 |

### 6.4 时序曲线

![占用数时序](figures/occupancy_timeline.svg)

### 6.5 座位 ROI 布局

![座位 ROI](figures/seat_map.svg)

## 7. 现场部署与验收

### 7.1 上线前

1. **标定**：在画面中选 8 个地面点（四角 + 四边中点），量取平面坐标；`python -m vision.seat_mapping calibrate --config configs/demo_canteen.json --out reports/calibration.json`。
2. **验收标定**：`reprojection_rmse_m ≤ 0.08 m`，且逐点最大误差 ≤ 0.15 m；否则重新选点。
3. **座位图**：用 `seat_map.tables` 或显式 `seats` 配置，确保 ROI 不跨桌、不覆盖过道；现场用 `roi_mask` 叠加到视频抽查。
4. **采样频率**：建议 5~10 FPS 输入；低于 2 FPS 时需按实际帧间隔重新整定 `enter_hold_s / exit_hold_s`。
5. **坐标单位**：标定增强路径的 `configs/*.json` 用米；仓库原有的 `config/seats.json` 用原图像素，二者不要混用。`SeatMap.from_layout()` 可直接读取后者。

### 7.1.1 接入现有仓库

1. 把 `vision/seat_mapping.py`、`vision/state_machine.py` 覆盖到仓库对应位置；
2. `vision/pipeline.py` 不需要改，继续 import `assign_seats` / `SeatStateMachine`；
3. 跑 `python vision/run_video.py --mock` 或 `SEAT_SOURCE=vision` 验证链路；
4. 需要增强模式时，再引入 `vision/seat_pipeline.py` 和标定配置。

```python
# 旧链路（像素多边形 + 帧计数）
from vision.seat_mapping import assign_seats
from vision.state_machine import SeatStateMachine

mapping = assign_seats(layout, [(track.id, track.det.foot), ...])
machine = SeatStateMachine(seat_ids, confirm_frames=3, release_frames=3)
states = machine.update(set(mapping), confidences, ts=time.time())
```


### 7.2 现场标注与复核

- 抽取 3 个时段（空闲、午高峰、收尾）各 5~10 分钟，逐秒标注每个座位 `occupied/empty`；
- 用 `tools/evaluate.py` 的数据接口替换合成检测，重跑本报告；
- 至少统计：状态准确率、占用 F1、误切换/min、入座/离座延迟；
- 空位图验收建议：**占用精确率 ≥ 97%、召回率 ≥ 95%**；误切换先记录 1 小时现场基线，建议目标 **≤ 5 次/座位/小时**。本合成压测默认档为 **8.25 次/座位/小时**，属于高行人流量压力场景（每帧约 0.75 个行人，折算约 90 人/分钟），现场通常会更低；若仍偏高，优先收紧 `max_distance_m / roi_margin_m`，再增大 `exit_hold_s`。

### 7.3 运行时

```python
from vision.seat_pipeline import load_scene, SeatOccupancyPipeline

pipeline = SeatOccupancyPipeline(load_scene("configs/demo_canteen.json"))
payload = pipeline.process(detections, now=time.monotonic())
# 断流:
payload = pipeline.tick(now=time.monotonic())
```

- `process()` 内部会做匹配、状态更新、快照；返回 JSON 友好的 dict；
- 事件只在状态变化时产生，可直接推送 WebSocket；
- 相机断流 3 s 后座位自动变 `UNKNOWN`，不会把断流当成全空。

## 8. 局限与风险

1. **合成数据不等于现场**：本报告的绝对数值用于验证实现与调参趋势；现场受遮挡、逆光、桌面反光、人员站立/走动影响，需重新标注评测。
2. **脚点误差**：坐姿时人体框底边不一定等于真实落座点，靠背、桌沿遮挡会造成 10~20 cm 偏差；建议算法 A 输出脚点，或按相机角度加 `roi_margin_m`。
3. **相邻座位歧义**：两人紧邻、一人站在两座之间时，Hungarian 仍可能错配；sticky 只能缓解。现场可通过缩小 ROI、提高 `max_distance_m` 精度、增加桌号先验改善。
4. **长时间静止/趴桌**：检测模型漏检会触发离座；可增大 `exit_hold_s` 或引入“桌面区域仍有人”的辅助证据。
5. **儿童/轮椅/行李**：座位 ROI 按成人尺度设计，特殊场景需单独标定；行李放在座位上也应视为占用。
6. **相机晃动/变焦**：单应矩阵失效，必须重新标定；建议增加标定板定期自检。

## 9. 复现

```bash
python -m tools.demo                 # 控制台演示
python -m tools.evaluate            # 生成 reports/accuracy_report.md + metrics.json
python -m unittest discover -s tests -v
```

本次运行：Python 3.12.14、NumPy 2.3.5、Windows-11-10.0.26200-SP0，评测耗时 160.6 s。

---

*本报告由 `tools/evaluate.py` 自动生成；修改场景/参数后重跑即可更新全部数字与图表。*
