# 术语表

| 术语 | 英文 | 说明 |
|---|---|---|
| 座位 | seat | 系统最小展示单元，对应 `config/seats.json` 的一个多边形 |
| 区域 | zone | 一组座位的分区，用于侧栏统计 |
| 空位 | free seat | 当前未被判为占用的座位 |
| 占用 | occupied | 连续 N 帧检测到人落在该座位 |
| 落脚点 | foot point | 人体框底边中点，用于判断人落在哪个座位 |
| ROI | region of interest | 座位/区域多边形 |
| 透视变换 | homography | 把摄像头画面映射到平面图的变换 |
| IoU | intersection over union | 两个检测框的重叠程度 |
| 跟踪 ID | track id / personId | 跟踪器给目标的临时编号，不关联身份 |
| 防抖 | hysteresis / debounce | 连续多帧一致才切换状态，避免闪烁 |
| 快照 | snapshot | 某一时刻的完整座位状态 JSON |
| 数据契约 | data contract | 前后端约定的字段和语义，见 `docs/api.md` |
| SSE | Server-Sent Events | 服务器单向推送，本项目用 `event: state` |
| mock | mock source | 内置模拟器，不需要摄像头/模型 |
| file | file source | 读取 `data/state.json` |
| vision | vision source | 进程内运行检测/跟踪流水线 |
| MAE | mean absolute error | 平均绝对误差，用于空位计数 |
| P95 | 95th percentile | 95% 请求的延迟上界 |
| 域差异 | domain gap | 公开数据/模拟数据与真实食堂的分布差异 |
| 降级 | fallback | 视觉失败时退回 mock，保证服务可用 |
