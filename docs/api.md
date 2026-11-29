# API 契约

Base URL: `http://127.0.0.1:8000`

## 1. GET /api/config

座位布局。前端启动时拉一次，用于绘制底图。

```json
{
  "cameraId": "canteen-01",
  "image": { "width": 1920, "height": 1080 },
  "seats": [
    {
      "id": "A1",
      "label": "A1",
      "zone": "A",
      "polygon": [[610.0, 300.0], [710.0, 300.0], [700.0, 413.3], [620.0, 413.3]],
      "center": [660.0, 356.7]
    }
  ]
}
```

| 字段 | 说明 |
|---|---|
| `image` | 摄像头原始分辨率，多边形坐标都在这个坐标系里 |
| `polygon` | 座位四角，顺序无所谓，必须凸/简单多边形 |
| `center` | 标签绘制位置，缺省时前端取多边形均值 |
| `zone` | 分区名，用于侧栏统计 |

## 2. GET /api/state

当前快照（可轮询，前端 SSE 失败时每 2.5s 兜底一次）。

```json
{
  "ts": 1764384000.12,
  "version": 42,
  "cameraId": "canteen-01",
  "source": "mock",
  "stats": { "total": 48, "occupied": 21, "free": 27, "occupancyRate": 0.4375 },
  "seats": [
    { "id": "A1", "occupied": false, "confidence": 0.0, "since": 1764383998.0, "personId": null },
    { "id": "A2", "occupied": true, "confidence": 0.93, "since": 1764383990.0, "personId": 7 }
  ]
}
```

| 字段 | 说明 |
|---|---|
| `version` | 单调递增，前端据此丢弃乱序/重复消息 |
| `stats.total` | 必须等于 `config.seats.length` |
| `confidence` | 占用置信度；空位为 0 |
| `since` | 当前状态开始时间（Unix 秒），可用于"已空 3 分钟"这类提示 |
| `personId` | 跟踪 ID，仅调试用，**不关联身份** |

## 3. GET /api/stream

Server-Sent Events，单向推送。事件名 `state`，data 为与 `/api/state` 完全相同的 JSON。

```text
event: state
data: {"ts":1764384000.12,"version":43,...}

: ping
```

前端用法：

```js
const es = new EventSource("/api/stream");
es.addEventListener("state", (ev) => apply(JSON.parse(ev.data)));
```

## 4. GET /api/health

```json
{ "status": "ok", "source": "mock", "seats": 48, "uptime": 12.4, "version": 25 }
```

## 5. file 模式的 state.json

`vision/run_video.py` 输出、`FileSource` 读取的文件，格式与 `/api/state` 一致（缺 `version` 也没关系，后端会补）。

写入采用"临时文件 + 原子替换"，避免后端读到半个 JSON。

## 约定

- 所有坐标单位是**原图像素**，不做归一化。
- 时间戳统一用 Unix 秒（float）。
- 未知座位一律按空位处理；新增座位只需改 `config/seats.json`，无需改代码。
