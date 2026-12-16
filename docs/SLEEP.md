# SLEEP — 睡眠打卡后端方案

日期：2026-12-15 · 状态：已实现（`backend/app/services/sleep.py`，测试 `backend/tests/test_sleep.py`） · schema v7 → v8

实现补充：错误响应为 `{"error": <code>, "detail": ..., "current"?: SleepSession}`，code 取 §3 中的名字，另有 `future_time`、`too_old`、`revision_conflict`、`idempotency_key_reused`（同一个 key 用在了另一种操作上）、`not_found`。`at` 早于服务器时间 2 分钟以上时来源记为 `offline`。另加 `GET /sleep/sessions/{id}`。

## 0. 范围

- 只做**记录**：睡觉打卡、起床打卡、算时长、看历史、补录或修改。
- **不做分析，不接 AI**：不进分类器、计划生成、今日提醒、完成证据，也不在 MCP 中暴露。
  不计算评分、规律性或建议。历史页只列出每晚的时间和时长。
- 不改动任何现有端点。`POST /api/v1/records` 和
  `GET /api/v1/reminders?status=pending&today=true&include_done=true` 的请求、响应和语义都不变。
- 时区固定为 `Asia/Shanghai`（无夏令时）。存储一律用 UTC ISO-8601，与 `timeutil` 一致。

> 注意：`docs/AGENTX.md` 写有“当前不扩展手机界面”。睡眠打卡是用户这次明确提出的新需求，
> 与 AI 决策层无关，合并前请维护者确认这一点。

## 1. 数据结构

新增一张表。睡眠属于结构化的时间状态，和提醒、调度一样以 SQLite 为权威（见 DATA.md §1）。

```sql
CREATE TABLE IF NOT EXISTS sleep_sessions (
    id               TEXT PRIMARY KEY,              -- slp_YYYYMMDD_xxxxxxxx
    sleep_at         TEXT NOT NULL,                 -- UTC ISO，入睡打卡时间
    wake_at          TEXT,                          -- UTC ISO，起床打卡时间；睡眠中为 NULL
    night_date       TEXT NOT NULL,                 -- 归属夜，YYYY-MM-DD，见 §3.1
    duration_min     INTEGER,                       -- 冗余字段，wake_at 写入或修改时重算
    status           TEXT NOT NULL DEFAULT 'sleeping'
                     CHECK (status IN ('sleeping', 'completed', 'incomplete')),
    sleep_source     TEXT NOT NULL DEFAULT 'tap',   -- tap | offline | manual
    wake_source      TEXT,                          -- tap | offline | manual | NULL
    sleep_request_id TEXT,                          -- 睡觉打卡的 Idempotency-Key
    wake_request_id  TEXT,                          -- 起床打卡的 Idempotency-Key
    revision         INTEGER NOT NULL DEFAULT 1,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    deleted_at       TEXT
);
-- 同一时刻最多一条“睡眠中”
CREATE UNIQUE INDEX IF NOT EXISTS ux_sleep_open
    ON sleep_sessions(status) WHERE status = 'sleeping' AND deleted_at IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_sleep_req
    ON sleep_sessions(sleep_request_id) WHERE sleep_request_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_wake_req
    ON sleep_sessions(wake_request_id) WHERE wake_request_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_sleep_night ON sleep_sessions(night_date DESC);
```

- 状态：`sleeping`（已打睡觉卡）→ `completed`（已打起床卡）；`incomplete` 表示忘了起床打卡，并且用户选择不补，
  此时时长为空。
- 修改历史复用现有 `doc_revisions`（`doc_type='sleep'`，存修改前的 JSON 快照），操作写入 `audit_log`。
  不新增修订表。
- 不设备注字段。想写感受请写普通记录，这样也避免睡眠数据进入 AI 链路。
- `ids._PREFIX` 增加 `"sleep": "slp"`。

## 2. v7 → v8 迁移草案

沿用现有机制：`SCHEMA` 中的 `CREATE ... IF NOT EXISTS` 加上 `_migrate` 中的增量迁移。

1. `db.py`：`SCHEMA_VERSION = 8`，把 §1 的 DDL 追加到 `SCHEMA` 字符串末尾。
2. `_migrate` 无需改动：新表是纯新增，没有回填，也不改动旧列。
3. 升级：启动时 `init_schema()` 自动建表，`schema_meta.version` 写为 8，旧数据不受影响。
4. 降级到 v7 代码：旧代码不认识这张表，也不会读写它；`schema_meta.version` 会被写回 7，不会报错。
   睡眠数据留在库中，重新升级后恢复可见。
5. 备份：`admin/backup` 已包含 SQLite 快照，睡眠数据随之备份，无需改动。
6. 测试：新增 `tests/test_sleep.py`；现有测试（尤其是 records、today_reminders、consistency）应原样通过。

**版本号协调**：另一会话正在设计“承诺层”（`docs/COMMITMENTS.md`），它可能也提出 v7→v8。
两者谁先合并谁用 v8，后合并的一方改为 v9。由于两边都是纯新增建表，顺序互不影响。
合并前请在两份文档中确认最终编号。

## 3. 规则与边界情况

### 3.1 跨午夜与归属夜

`night_date` 取入睡时刻的上海本地时间**减 12 小时**后的日期：

| 入睡（上海） | 起床（上海） | night_date | 显示 |
|---|---|---|---|
| 12/15 23:40 | 12/16 07:10 | 2026-12-15 | 12/15 夜 · 7 小时 30 分 |
| 12/16 01:30 | 12/16 08:00 | 2026-12-15 | 12/15 夜 · 6 小时 30 分 |
| 12/16 13:30 | 12/16 14:10 | 2026-12-16 | 12/16 · 40 分（午睡同样记录） |

时长统一用 `wake_at - sleep_at` 计算，按分钟向下取整，与是否跨午夜无关。同一归属夜允许有多条记录（例如午睡），列表按 `sleep_at` 排序。

### 3.2 校验

- `wake_at > sleep_at`，并且时长不超过 20 小时，否则返回 422 `invalid_range`。
- 打卡时间最多比服务器时间晚 5 分钟（容忍时钟误差）。离线打卡带上的 `at` 最早可到 7 天前，再早的请走补录接口。
- 不同记录之间的时间不能重叠（已删除的不算），否则返回 422 `overlap`，响应附上冲突记录的 id。

### 3.3 重复点击与幂等

- 每次打卡由客户端生成 UUID，放在 `Idempotency-Key` 请求头里（与记录创建一致）。
  客户端重试时复用同一个 key。同 key 重放返回首次的结果（`idempotency` 表，scope 为 `sleep.start` / `sleep.end`），
  响应带 `replayed: true`。
- **不同 key 的连点**：
  - 已有“睡眠中”且开始不到 10 分钟时，再点睡觉打卡返回该记录（200，`deduped: true`），不新建；
  - 刚完成不到 10 分钟时，再点起床打卡返回该记录（200，`deduped: true`），不改起床时间。
- 唯一索引 `ux_sleep_open` 在数据库层兜底，避免并发时出现两条“睡眠中”。

### 3.4 忘记起床打卡

- `GET /sleep/current` 在“睡眠中”超过 16 小时时返回 `stale: true`。客户端此时不显示“睡眠中”，改为提示：
  “昨晚 23:40 开始的睡眠没有起床时间”，提供 **补填起床时间** 和 **不补了** 两个选项。
  “不补了”把这条标为 `incomplete`，时长为空。
- 有未结束的记录时又点了睡觉打卡（超出 10 分钟连点窗口）：返回 409 `sleep_open`，附上该记录。
  客户端提问“上一次还没起床打卡”：补填起床时间，或者把上一条标为未完成后开始新的。
  请求体加 `"close_previous": "incomplete"` 即可一步完成。
- 服务器**不会**自动猜测起床时间，也不会定时自动关闭记录。

### 3.5 补录与修改

- 补录：`POST /sleep/sessions`，同时给出 `sleep_at` 和 `wake_at`，来源记为 `manual`。
- 修改：`PATCH /sleep/sessions/{id}`，请求体必须带 `revision`，不一致时返回 409 并附当前版本，避免覆盖其他设备的修改。
  修改前把旧值快照写入 `doc_revisions`，修改后重算 `night_date` 和 `duration_min`。
- 删除：`DELETE /sleep/sessions/{id}` 为软删除（写 `deleted_at`），历史保留，与记录的删除方式一致。

### 3.6 离线与本地兜底

客户端把打卡动作（类型、本机时刻、UUID）放进本地队列，并立即显示“睡眠中 · 未同步”。
联网后按顺序重放，服务器以请求里的 `at` 为准，来源记为 `offline`。服务器不可用时，App 仍能打卡并查看本地最近的状态。

## 4. API（新增，均在 `/api/v1` 下，Bearer 认证与现有接口相同）

| 方法 | 路径 | 说明 | 成功 |
|---|---|---|---|
| POST | `/sleep/start` | 睡觉打卡。体：`{at?, close_previous?}`；头：`Idempotency-Key` | 201 新建 / 200 重放或去重 |
| POST | `/sleep/end` | 起床打卡。体：`{at?, session_id?}`；没有进行中的记录时返回 409 `no_open_session` | 200 |
| GET | `/sleep/current` | `{session: SleepSession \| null, stale: bool}` | 200 |
| GET | `/sleep/sessions` | `?from=YYYY-MM-DD&to=YYYY-MM-DD&limit=30`，按 `night_date` 倒序 | 200 `[SleepSession]` |
| POST | `/sleep/sessions` | 补录完整一晚：`{sleep_at, wake_at}` + `Idempotency-Key` | 201 |
| PATCH | `/sleep/sessions/{id}` | `{sleep_at?, wake_at?, status?, revision}` | 200 / 409 / 422 |
| DELETE | `/sleep/sessions/{id}` | 软删除 | 204 |

`at` 缺省时用服务器当前时间。客户端应总是带上点击时刻，这样离线重放才准确。

响应（snake_case，与现有 `JSONDecoder.lumora` 兼容）：

```json
{
  "id": "slp_20261215_3fa9c0d1",
  "sleep_at": "2026-12-15T15:40:00Z",
  "wake_at": "2026-12-15T23:10:00Z",
  "night_date": "2026-12-15",
  "duration_min": 450,
  "status": "completed",
  "sleep_source": "tap",
  "wake_source": "tap",
  "revision": 1,
  "created_at": "2026-12-15T15:40:02Z",
  "updated_at": "2026-12-15T23:10:01Z",
  "replayed": false,
  "deduped": false
}
```

兼容性：

- 只新增路由，现有路由的路径、参数、字段和状态码都不变。
- 可以在 `GET /meta` 响应中加一个 `features: {"sleep": true}`。旧版 Swift 解码器会忽略未知字段，因此兼容。
  新客户端在 `features` 缺失或 `/sleep/current` 返回 404 时隐藏睡眠入口，以兼容旧服务器。
- 读写 scope 与现有令牌相同（读接口需要 read，写接口需要 write）。

## 5. 是否同时写入 Markdown

**v1 不写入。** 理由：

1. 写进 `records/` 会被当成用户记录，触发分类器、计划提取和完成证据判定，违反“不联动、不走 AI”。
   还会出现在今日提醒的关联记录和全文搜索里。
2. 睡眠是结构化时间数据，不是用户原文。DATA.md 中提醒、调度这类状态数据都以 SQLite 为权威，睡眠也归入这一类。
3. 原文保护不受影响：不改动任何 Markdown，也不生成任何记录。

后续可选：增加一个只写不读的导出命令 `python -m app.cli export-sleep`，生成 `sleep/YYYY-MM.md` 月表，
供人工查看或备份。它放在 `records/` 之外，不被 `sync_all` 和 `reindex` 导入。合并时在 DATA.md §1 的表中补一行
“睡眠打卡 → SQLite 权威”。

## 6. 实现清单（确认后）

- `db.py`：DDL + `SCHEMA_VERSION`；`ids.py`：前缀。
- `services/sleep.py`：start/end/current/list/create/patch/delete，事务内完成校验、幂等和快照。
- `api.py`：新路由；`schemas.py`：请求模型。不改 `mcp_server.py`、planner、classifier、reminders。
- `tests/test_sleep.py`：同 key 重放；不同 key 连点去重；跨午夜的 `night_date`；离线 `at`；重叠返回 422；
  `stale` 判断；`close_previous`；PATCH 版本冲突；软删除；并确认 records 和今日提醒的响应不变。
- iOS：`SleepSession` 模型、`APIClient` 的 5 个方法、本地队列，界面按选定的设计稿实现。
