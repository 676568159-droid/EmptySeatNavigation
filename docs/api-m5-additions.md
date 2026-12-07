# API 契约增量（成员5 · 后端服务）

> 本文件是提交给**成员1**合并进 `docs/api.md` 的增量说明。按协作规则第 1 条
> 「接口先行」，先把契约写清楚，再动代码——这次改动**全部是增量**：
> 已有字段一个没删、没改名，`frontend/` 不需要任何修改就能继续跑。

## 0. 兼容性结论

| 对象 | 影响 |
|---|---|
| `frontend/app.js` | 无需改动（新增字段一律被忽略） |
| `vision/run_video.py` 写出的 `state.json` | 无需改动（缺 `version` 由后端补） |
| 现有 `tests/smoke.py` | 通过（42 个既有测试仍然全绿） |
| 现有 4 个旧端点 | 语义不变，仅 `GET /api/state` 多两个响应头 |

两条语义澄清（原来的文档没写死，容易被误用）：

1. **`version` 只保证单调递增，不保证从 1 开始。** 后端启动时用「启动时刻的毫秒数」
   给版本号打底，服务重启后版本号不会回退——否则前端 `apply()` 里
   `if (snap.version <= state.version) return;` 会让大屏在重启后永久停在旧画面。
2. **`/api/health` 的 `status` 值域是 `ok` / `degraded`**，`degraded=true` 表示
   「数据还在推，但不再是可信实时数据」（断流、文件不更新、没有摄像头退回 mock）。

## 1. `GET /api/state`（增强）

响应体结构完全不变，新增两个响应头：

```http
HTTP/1.1 200 OK
Content-Type: application/json
Cache-Control: no-store
X-Seat-Version: 1764901234567
```

| 头 | 用途 |
|---|---|
| `X-Seat-Version` | 与响应体 `version` 相同，方便 `curl -I`、压测脚本、离线排查直接看版本 |
| `Cache-Control: no-store` | 防止手机浏览器/代理缓存旧座位图 |

## 2. `GET /api/stream`（增强，仍是 SSE）

事件格式在原有的 `event: state` 之上补齐了 SSE 标准字段：

```text
retry: 3000

id: 1764901234567
event: state
data: {"ts":1764901234567.12,"version":1764901234567,...}

: ping 1764901240567
```

| 新增 | 说明 |
|---|---|
| `retry:` 首帧 | 告诉 `EventSource` 重连间隔（默认 3000 ms，`SSE_RETRY_MS` 可调） |
| `id:` | 事件版本号。浏览器重连时会自动带 `Last-Event-ID`，后端据此补发漏掉的快照 |
| `: ping` | 空闲心跳（默认 15 s，`SSE_HEARTBEAT` 可调），防止反向代理掐掉长连接 |
| 503 | 并发连接超过 `SSE_MAX_CLIENTS`（默认 64）时返回 `{"detail":"too many SSE clients",...}` + `Retry-After: 5` |

**断线补发语义**：`Last-Event-ID: N` 时，后端从历史环形缓冲里补发 `version > N`
的快照，最多 `SSE_REPLAY_MAX` 条（默认 20）。补发只用于"补上断点"，前端仍然按
`version` 丢弃重复。环形缓冲长度由 `HISTORY_SIZE`（默认 600 ≈ 5 分钟 @ 2 FPS）控制。

## 3. `GET /api/health`（增量字段）

```json
{
  "status": "ok",
  "source": "vision",
  "seats": 48,
  "uptime": 128.4,
  "version": 1764901234567,
  "degraded": false,
  "sourceStatus": "ok",
  "sourceDetail": "vision",
  "clients": 2,
  "snapshotAgeMs": 118.4,
  "latencyP95Ms": 402.1,
  "historySize": 240
}
```

| 新字段 | 说明 |
|---|---|
| `degraded` | `true` = 数据仍在推但不可信（断流/文件过期/退回 mock） |
| `sourceStatus` | 数据源状态：`ok` / `stale` / `missing` / `degraded` / `starting` / `error` |
| `clients` | 当前 SSE 连接数 |
| `snapshotAgeMs` | 最近一条快照的 `ts` 到现在多久（判断"发布循环是否还活着"） |
| `latencyP95Ms` | 滑动窗口内发布延迟 p95（`ts` → 发布） |
| `historySize` | 历史缓冲当前条数 |

## 4. `GET /api/source`（新）

数据源自己报状态，答辩时"这是真实画面还是模拟数据"就看 `detail.simulated`。

```json
{
  "source": "vision",
  "degraded": false,
  "detail": {
    "name": "vision",
    "status": "ok",
    "stale": false,
    "degraded": false,
    "simulated": false,
    "detector": "yolo",
    "state": "running",
    "restarts": 0,
    "frameAgeSeconds": 0.11,
    "staleAfterSeconds": 5.0,
    "source": {"kind": "stream", "url": "rtsp://***@10.0.0.2/live"},
    "capture": {
      "frames": 1830, "fps": 4.98, "opens": 1, "reconnects": 0,
      "readErrors": 0, "loops": 0, "backend": "auto",
      "resolution": "1920x1080", "lastError": null, "lastFrameAgeMs": 110.0
    }
  }
}
```

三种 `detail` 各有侧重（都是同一层字段，不会缺键）：

- `mock`：`simulated=true`、`ticks`、`fallbackReason`（如果是从 vision 降级来的）
- `file`：`path`、`fileAgeSeconds`、`staleAfterSeconds`、`reads`、`errors`
- `vision`：`detector`、`state`、`restarts`、`frameAgeSeconds`、`capture{...}`

**脱敏约定**：RTSP 地址里的 `user:pass` 在**所有出口**都打码成 `rtsp://***@host/path`
（`/api/source`、`/api/metrics` 的 `config.video_source`、启动日志、`capture.lastError`），
实现统一在 `backend/app/redact.py`，不要在别处再拼一个"看起来已脱敏"的字符串。

**`waitingFirstFrame`（vision 专属）**：`true` = 进程起来了但还没收到任何一帧。
这种情况下 `frameAgeSeconds` 从**启动时刻**算起，超过 `VISION_STALE_AFTER` 同样标
`stale=true`（`/api/health` 随之 `degraded=true`），避免"摄像头根本没画面"被当成正常。

## 5. `GET /api/history`（新）

```json
{
  "cameraId": "canteen-01",
  "source": "file",
  "count": 3,
  "latestVersion": 1764901234567,
  "items": [ { "...": "与 /api/state 完全相同的快照结构" } ]
}
```

参数：`limit`（1~1000，默认 60）、`since`（只返回 `version > since`）。
用途：离线复盘、评测对齐、前端"最近 30 秒空位曲线"。

## 6. `GET /api/metrics`（新）

`?format=json`（默认）返回：

```json
{
  "uptime": 128.4,
  "windowSeconds": 120.0,
  "counters": {"publish_total": 240, "publish_skipped_total": 12, "sse_connections_total": 5},
  "gauges": {"snapshot_age_ms": 118.4, "sse_clients": 2, "source_ok": 1},
  "windows": {"publish_latency_ms": {"count": 240, "p50": 12.3, "p95": 402.1, "max": 1200.0}},
  "store": {"version": 1764901234567, "publishCount": 240, "historySize": 240, "subscribers": 2},
  "sse": {"limiter": {"active": 2, "limit": 64, "rejected": 0}, "subscribers": []},
  "config": {"source": "vision", "push_interval": 0.5, "sse_heartbeat": 15.0}
}
```

`?format=prometheus` 返回 `text/plain; version=0.0.4`，指标名以 `seat_` 为前缀
（`seat_publish_total`、`seat_sse_clients`、`seat_publish_latency_ms{quantile=...}`）。

另外根路径 `GET /metrics` 直接给 Prometheus 文本，方便不改抓取配置。

## 7. 错误码约定

| 场景 | 状态码 | 说明 |
|---|---|---|
| SSE 连接超过上限 | 503 | 带 `Retry-After: 5`，客户端退避即可 |
| 座位布局文件缺失 | 启动即失败 | `FileNotFoundError: seat config not found`，提示跑 `tools/gen_seats.py` |
| 数据源不可用 | 200 + `degraded:true` | **不返回 5xx**：大屏要一直有东西显示，降级信息走 `/api/health` 与 `/api/source` |
