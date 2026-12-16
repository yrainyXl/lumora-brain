# 有效承诺层设计（AgentX 第 3 步）

日期：2026-12-15 · 状态：设计稿，未实现 · 对应 schema v8 → v9（v8 已由睡眠打卡的 `sleep_sessions` 占用）

本文只描述设计，不改变运行时行为。基线问题来自 [第四轮盲测基线](../research/blind/results/baseline-rules/summary.md)（无模型配置 3/24 用例、30/63 检查点）。第 4 步的检索选型在 §7 留出接口。

## 0. 结论先行

1. 记录原文仍以 Markdown 为准。在它和“今日提醒”之间新增一层 **有效承诺**（`commitments`）。这层有稳定 ID、事件日志、逐次发生（occurrence）和分段完成证据，权威数据保存在 SQLite，与提醒和调度属于同一类。
2. 模型只**提出**操作（创建、改期、取消、暂停、恢复、完成、提前复盘），由程序校验后写入事件日志。承诺的当前状态由事件折叠得到。记录被编辑或删除时，回滚它产生的事件，再重新折叠。
3. 今日视图不再从“最近 7 天的记录”中提取计划，改为把“今天到期的有效承诺”**投影**成 `reminders` 行。行格式、`id`/`status`/`resolved_at`/`source_ids` 的语义都不变。长期限不再受回看窗口和每日过期影响。
4. 每条记录版本最多调用一次模型。上下文只含检索出的少量有效承诺（以别名表示）和少量原文片段。模型不可用时，用规则建立带明确日期的承诺；改动和完成排队，模型恢复后按记录顺序补判。
5. 开关 `LUMORA_COMMITMENTS_MODE=off|shadow|live` 默认为 `off`。`shadow` 只写承诺表和影子投影，不写真实提醒，可与现有 planner 的输出逐日对比。

## 1. 数据分层

| 层 | 内容 | 权威性 | 可否重建 |
|---|---|---|---|
| L0 原文 | `records/*.md`，以及 SQLite `records`、`record_revisions`、`records_fts` | Markdown 权威（不变） | 是 L1、L2 的来源 |
| L1 派生认知 | `record_classifications`、`plan_extractions`（现有）；新增 `commitment_proposals`（模型或规则对某个记录版本提出的操作） | 缓存 | 可删除，重放即可重建（重放可能需要再次调用模型） |
| L2 有效承诺 | 新增 `commitments`、`commitment_events`、`commitment_occurrences`、`commitment_evidence` | SQLite 权威 | 记录来源的事件可从 L0+L1 按序重放；用户在提醒上的操作（`source_kind=user_action`）只保存在这里，必须随数据库备份 |
| L3 投影 | `reminders` 中 `meta.plan_kind='commitment'` 的行；影子模式写 `commitment_projection` | 派生 | 由 L2 随时重算 |

原则：

- 承诺不写回 Markdown，也不修改用户原文。是否另外导出为只读的 `commitments/` 文件，留作未决问题（§9）。
- L2 的每一次变化都能追溯到一个来源：某条记录的某个版本（`record_id + content_hash`）中的一段原文，或者某次用户操作，或者系统事件（到期、迁移）。
- 承诺 ID（`cmt_…`）、目标 ID（`goal_…`）、提醒 ID 都**不得**写进 `source_ids`。`source_ids` 只放仍然存在的 `records.id`。

### 1.1 schema v9 草案

新增的表全部用 `CREATE TABLE IF NOT EXISTS` 创建，不修改任何 v8 表（含 v8 新增的 `sleep_sessions`）的结构。

```sql
-- 有效承诺：当前状态（由 commitment_events 折叠得到，事务内同步更新）
CREATE TABLE IF NOT EXISTS commitments (
    id TEXT PRIMARY KEY,                 -- cmt_<ulid>，稳定，改期、暂停、恢复都不换 ID
    kind TEXT NOT NULL CHECK (kind IN
        ('task','event','checkpoint','recurring','monitor','review')),
    title TEXT NOT NULL,                 -- 简短陈述，投影成提醒标题
    goal_id TEXT,                        -- 只能是存在的 goals.id
    status TEXT NOT NULL CHECK (status IN
        ('active','paused','done','cancelled','superseded','expired')),
    schedule TEXT NOT NULL,              -- JSON，见 §1.2
    next_due TEXT,                       -- 下一个未完成发生的本地日期，便于建索引
    window_end TEXT,                     -- 日程的最后一天；为空表示开放式
    resume_on TEXT,                      -- 暂停时约定的恢复日期，可为空
    origin_record_id TEXT NOT NULL,      -- 创建它的记录
    origin_content_hash TEXT NOT NULL,
    last_record_id TEXT NOT NULL,        -- 决定当前版本的记录（改期、恢复）
    supersedes TEXT,                     -- 被它替代的旧承诺
    superseded_by TEXT,
    topic_key TEXT NOT NULL DEFAULT '',  -- 归一化主题，用于去重和检索，例如“季度报告”
    dedupe_key TEXT NOT NULL UNIQUE,     -- 见 §2.4
    created_by TEXT NOT NULL CHECK (created_by IN ('model','rules','user','migration')),
    mode TEXT NOT NULL DEFAULT 'live' CHECK (mode IN ('live','shadow')),
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    closed_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_cmt_status_due ON commitments(mode, status, next_due);
CREATE INDEX IF NOT EXISTS ix_cmt_topic ON commitments(topic_key, status);
CREATE INDEX IF NOT EXISTS ix_cmt_origin ON commitments(origin_record_id);
CREATE INDEX IF NOT EXISTS ix_cmt_goal ON commitments(goal_id, status);

-- 逐次发生：周期事项每次独立；一次性事项只有一行
CREATE TABLE IF NOT EXISTS commitment_occurrences (
    commitment_id TEXT NOT NULL,
    occurrence_date TEXT NOT NULL,       -- 本地日期 YYYY-MM-DD
    status TEXT NOT NULL CHECK (status IN
        ('scheduled','done','skipped','moved','lapsed','cancelled')),
    reminder_id TEXT,                    -- 投影出的提醒行（live）
    locked_by_user INTEGER NOT NULL DEFAULT 0,  -- 用户亲手打勾或忽略后，模型不能改
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (commitment_id, occurrence_date)
);
CREATE INDEX IF NOT EXISTS ix_occ_date ON commitment_occurrences(occurrence_date, status);

-- 完成证据：一条记录可切成多段，每段最多完成一次发生
CREATE TABLE IF NOT EXISTS commitment_evidence (
    record_id TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    segment TEXT NOT NULL,               -- 's{start}-{end}'，按记录正文的字符偏移
    commitment_id TEXT NOT NULL,
    occurrence_date TEXT NOT NULL,
    excerpt TEXT NOT NULL DEFAULT '',    -- 原文片段 ≤60 字
    event_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (record_id, content_hash, segment),
    UNIQUE (commitment_id, occurrence_date)
);

-- 事件日志：只追加；被拒绝的操作也记一条，供诊断
CREATE TABLE IF NOT EXISTS commitment_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    commitment_id TEXT,                  -- 拒绝时可能为空
    op TEXT NOT NULL,                    -- create|reschedule|cancel|pause|resume|complete|
                                         -- advance|rebook|revert|expire|user_done|user_skip
    from_status TEXT, to_status TEXT,
    occurrence_date TEXT,
    payload TEXT NOT NULL DEFAULT '{}',  -- 新日程、原始目标别名、模型给的日期表达式等
    source_kind TEXT NOT NULL CHECK (source_kind IN ('record','user_action','system','migration')),
    record_id TEXT, content_hash TEXT, segment TEXT,
    proposal_id TEXT,
    idem_key TEXT NOT NULL UNIQUE,
    outcome TEXT NOT NULL CHECK (outcome IN ('applied','noop','rejected','reverted')),
    reason TEXT NOT NULL DEFAULT '',     -- 拒绝原因代码，见 §2.3
    mode TEXT NOT NULL DEFAULT 'live',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_cev_commitment ON commitment_events(commitment_id, id);
CREATE INDEX IF NOT EXISTS ix_cev_record ON commitment_events(record_id, content_hash);
CREATE INDEX IF NOT EXISTS ix_cev_outcome ON commitment_events(outcome, reason, created_at);

-- L1：每个记录版本的操作提案（模型或规则产生），也是调用缓存
CREATE TABLE IF NOT EXISTS commitment_proposals (
    id TEXT PRIMARY KEY,
    record_id TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    context_hash TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    retriever TEXT NOT NULL DEFAULT 'structured',
    model TEXT NOT NULL DEFAULT '',      -- 'rules' 表示纯规则提案
    status TEXT NOT NULL CHECK (status IN ('ok','error','skipped','pending_model')),
    ops TEXT NOT NULL DEFAULT '[]',
    error TEXT,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (record_id, content_hash, context_hash, prompt_version, model)
);
CREATE INDEX IF NOT EXISTS ix_cprop_status ON commitment_proposals(status, created_at);

-- 影子投影：shadow 模式下代替 reminders
CREATE TABLE IF NOT EXISTS commitment_projection (
    local_date TEXT NOT NULL,
    commitment_id TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL,                -- pending|done
    source_ids TEXT NOT NULL DEFAULT '[]',
    resolved_at TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (local_date, commitment_id)
);
```

`reminders` 表的结构不变。投影行只在 `meta` 中增加三个键：`plan_kind: "commitment"`、`commitment_id`、`occurrence`。

### 1.2 日程（schedule）

用 JSON 统一表达，程序展开成发生日期：

| type | 字段 | 例子 |
|---|---|---|
| `once` | `date`，可选 `time` | “6月10日晚上交物业费” → `{"type":"once","date":"2027-06-10","time":"晚上"}` |
| `dates` | `dates[]` | “这周三和周五各跑步30分钟” → 两个日期，两次发生 |
| `daily` | `start`、`end`（可为空） | “这周一到周五每天背单词” |
| `checkpoint` | `date`、`anchor`、`offset_days` | “先体验一周” → 记录日期 +7；“9月24日到期前两天” → 9/24 −2 |

`time` 只用于展示，不推送，也不改变提醒的 `due_at`（投影统一为当天 06:00，与现有计划项相同）。

### 1.3 迁移、兼容与降级

- **v8 → v9**：`init_schema` 执行新表的 DDL，`_migrate` 写入 `schema_meta.version=9`。不修改现有列，不回填数据，迁移可以重复执行。
- **初始数据**：`mode=off` 时不写任何承诺。切到 `shadow` 或 `live` 前，可以运行 `python -m app.cli commitments rebuild --since 30d [--rules-only]`，按 `created_at` 顺序、以每条记录自己的时间作为逻辑时钟重放，生成承诺。实验期固定项和目标的 `next_action` 不迁移，仍由 planner 负责（§9）。
- **向后兼容**：旧客户端看到的投影行与现有 `plan_task` 行格式相同。v8 代码会忽略新表（v8 的 `_migrate` 会把版本号写回 8，无害；v9 再启动时会重新写成 9）。
- **降级（不回退代码）**：把 `MODE` 改为 `off` 后重启。投影器停止工作；当天已经投影的行保留到当天结束，次日由现有 `_expire_old_plan` 过期。如果需要立刻撤下，运行 `cli commitments retract --today`，把当天投影行标为 `ignored`，`feedback='commitments_off'`。
- **回退代码到 v8**：新表成为孤表，不影响运行。planner 的记录提取会自动恢复，因为它只在 `live` 模式下关闭（§3.4）。
- **备份**：新表随 SQLite 快照一起备份。用户操作事件只存在于 SQLite，这一点要写进维护者的部署说明。

## 2. 状态迁移

### 2.1 状态机

```
            create
              │
              ▼
   ┌────── active ◄──── resume ──── paused
   │        │  ▲ └──── pause ─────────▲
   │        │  │reschedule / advance
   │        │  └──────┘
   │        ├── complete（一次性）──► done
   │        ├── cancel ────────────► cancelled
   │        ├── 被新承诺替代 ───────► superseded
   │        └── 到期未完成（系统）──► expired ──reschedule / complete──► active / done
   │
   └─ revert（来源记录编辑或删除）：重新折叠事件，可能回到任意先前状态
```

| 从 \ 操作 | reschedule / advance | cancel | pause | resume | complete | rebook |
|---|---|---|---|---|---|---|
| active | ✓ | ✓ | ✓ | noop | ✓ | — |
| paused | ✓（仍为暂停，只改日程） | ✓ | noop | ✓ | ✗ `illegal_transition` | — |
| expired | ✓ → active | ✓ | ✗ | ✗ | ✓（补记完成） | — |
| done | ✗ | ✗ | ✗ | ✗ | noop | 新建并 `supersedes` |
| cancelled | 转为 rebook | noop | ✗ | 转为 rebook | ✗ | 新建并 `supersedes` |
| superseded | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |

- 周期承诺（`dates` 或 `daily`）的 `complete`、`cancel` 和 `reschedule` 可以带 `scope: occurrence`，只改变一次发生，承诺本身保持 `active`；全部发生结束后转为 `done` 或 `expired`。
- `advance`（提前复盘）是 `reschedule` 的特例：新日期必须早于原日期，且早于原日期的发生被视为未到期。它在日志中单独命名，便于统计。
- `rebook`：模型对已取消的承诺提出改期或恢复时，程序不复活旧承诺，而是新建一个承诺，令 `supersedes=旧ID`，标题沿用旧承诺。终止状态始终是终止状态。
- 用户在提醒上点完成、忽略或关闭，会写入 `user_done` 或 `user_skip` 事件，并把该次发生设为 `locked_by_user=1`。此后基于记录的完成或回滚都不能改变这次发生。
- `expired` 由系统写入：一次性承诺的到期日已过且未完成，次日 06:00 置为过期，默认不顺延（§9）。

### 2.2 一次处理的流程

1. `POST /api/v1/records` 照常同步写入 Markdown 和索引，不调用模型。后台任务调用 `commitments.process_record(record_id)`。
2. **准入**：来源必须属于 `classifier_allowed_sources` 且不在 `DENY_SOURCES` 中；疑似密钥的整条跳过（沿用 `sanitize_text`）。
3. **规则预处理**：切分子句，在子句的**任意位置**解析日期，得到候选的创建操作和变更线索（§4.3）。
4. **检索**：由 Retriever 选出候选承诺和原文片段（§4.2、§7）。
5. **模型提案**：如果缓存命中，直接复用提案；否则调用一次模型。模型不可用时，只采用规则提案，并把这个记录版本标为 `pending_model`。
6. **校验并应用**：在一个事务中逐条校验操作（§2.3），写入 `commitment_events`，然后更新 `commitments`、`occurrences` 和 `evidence`。某条操作被拒绝，不影响同一提案中的其他操作。
7. **投影**：刷新今天的提醒（live）或影子投影（shadow）（§3）。

### 2.3 校验顺序和拒绝原因

每条操作依次检查以下各项，第一个失败的检查给出原因代码，写入 `outcome='rejected'` 的事件。

| # | 检查 | 原因代码 |
|---|---|---|
| 1 | 字段齐全，`op` 和 `kind` 在枚举内 | `bad_op` |
| 2 | `target` 别名存在于本次可见的候选中（`C1…Ck`），没有拿目标别名（`G…`）当承诺用，不是原样抄来的真实 ID | `unknown_target` / `wrong_namespace` / `raw_id` |
| 3 | `evidence` 能在当前记录正文中找到，程序据此定位字符偏移 | `evidence_not_found` |
| 4 | `complete` 的证据段不含否定或未完成语（没/未/还没/不收件……） | `negated_evidence` |
| 5 | 同一记录版本中，证据段与已用的段不重叠 | `segment_reused` |
| 6 | 当前状态允许这次迁移（§2.1 表） | `illegal_transition` |
| 7 | 时间合法：新日期不早于记录的本地日期，且不晚于记录日期 +400 天；完成的对象必须在本记录之前创建；周期承诺只能完成记录当天那次发生；一次性承诺可以提前完成 | `past_date` / `beyond_horizon` / `before_source` / `future_occurrence` |
| 8 | 日期可核对：规则能解析出日期时，以规则结果为准，与模型给的不一致时记一次诊断但不拒绝；规则解析不了时，接受模型日期，前提是置信度 ≥0.7 | `date_mismatch`（诊断） / `low_confidence` |
| 9 | 去重（§2.4） | `duplicate`（`outcome=noop`） |
| 10 | 这次发生已被用户锁定 | `user_locked` |
| 11 | `complete` 只指向一个目标；同一证据段指向多个目标时一律拒绝 | `ambiguous_target` |

**诊断**：`GET /api/v1/admin/commitments/diagnostics?since=` 和 `cli commitments diagnose` 按原因汇总被拒绝的事件，列出 `record_id`、`proposal_id`、模型返回的原始 `target` 字符串和可见候选别名表的哈希。模型返回 `C9`（不存在）、`rec_…`（真实记录 ID）或 `cmt_…`（未暴露的真实 ID）时，都能在这里看到原值。

### 2.4 幂等键和去重

- **事件**：`idem_key = sha256(source_kind | record_id | content_hash | op | target_commitment_id 或新建的 dedupe_key | occurrence_date | segment)`。同一记录版本重放（包括重启、补跑、缓存命中）会得到相同的键，写入时遇到 `UNIQUE` 冲突，按 `noop` 处理。
- **用户事件**：`user:{reminder_id}:{action}:{occurrence}`。
- **新建承诺**：`dedupe_key = sha256(origin_record_id | segment | 归一化标题)`。如果已有 `active` 承诺的 `topic_key` 相同且下一次到期日相同，判为重复，事件记 `noop` + `duplicate`，不新建。重复的说法不会变成两条提醒。
- **投影行**：`reminders.dedupe_key = cmt:{commitment_id}:{occurrence_date}`，因此同一天同一事项只有一行，提醒 `id` 在当天保持稳定。

### 2.5 完成证据，及其与 `evidence_consumptions`、`task_completions` 的关系

一条记录完成多项时，按段切分：

- 模型对每项给出一个 `complete`，并附上**互不重叠**的原文片段。例如“快递取了”→ C1，“书也还了”→ C2。
- 程序在正文中定位每个片段，得到 `segment='s{start}-{end}'`。
- `commitment_evidence` 的主键 `(record_id, content_hash, segment)` 保证一段最多完成一项；`UNIQUE(commitment_id, occurrence_date)` 保证一次发生只被一段证据完成。
- 同一段同时指向两项（例如“PPT 弄完了”对应两份 PPT）属于 `ambiguous_target`，两项都不勾。

与现有两张表的关系：

| 表 | 现在的作用 | 在 live 模式下 |
|---|---|---|
| `evidence_consumptions` (PK `record_id, content_hash`) | 一个记录版本只能消费一次，防止刷新时误勾第二项 | **不再用于承诺投影行**，因为它的主键不支持多段。实验期固定项和 `weekly_review` 继续使用。为了防止两套系统重复消费，`planner._evidence_consumed` 的判断扩展为“该版本在 `evidence_consumptions` **或** `commitment_evidence` 中出现过”，承诺侧也做反向检查。也就是说，两套系统之间按整条记录互斥，多段完成只在承诺系统内部存在。 |
| `task_completions` (PK `reminder_id`) | 提醒的完成证据，编辑或删除记录时由 `recompute_record` 撤销 | 继续写入，作为**镜像**（`reminder_id` → 投影行，`record_id`、`evidence` 填完成片段），保证现有读取方和诊断不受影响。权威数据在 `commitment_evidence`。`recompute_record` 遇到 `plan_kind=commitment` 的行时跳过，交给 `commitments.on_record_changed` 处理。 |

### 2.6 编辑和删除

`records.update` 和 `records.delete` 在现有的 `recompute_record` 和 `invalidate_plan_record` 之后，调用 `commitments.on_record_changed(record_id)`：

1. 把该记录旧版本产生的所有 `applied` 事件标为 `reverted`，并写入对应的 `revert` 事件。
2. 对每个受影响的承诺，用剩余的 `applied` 事件重新折叠：
   - 创建事件被撤销 → 承诺转为 `cancelled`（`reason=source_removed`），之后由其他记录对它做的改动成为无效操作；
   - 完成事件被撤销 → 那次发生回到 `scheduled`，投影行回到 `pending`，`resolved_at=NULL`；
   - 改期或取消被撤销 → 恢复到上一个有效日程或状态。
   - 已被用户锁定的发生不动。
3. 如果是编辑，按 §2.2 处理新版本（新的 `content_hash` 产生新的幂等键）。

## 3. 与当日视图的衔接

### 3.1 投影规则

新增 `commitments.project_day(day, now)`，在下列时机调用：`ensure_daily_plan`（06:00 和每 30 分钟补跑一次）、`today_view` 刷新时、每条记录处理完后。投影过程如下：

1. 取 `mode=当前模式`、`status IN (active)` 的承诺，以及当天有已完成发生的承诺，按日程展开出 `occurrence_date = day` 的发生，排除 `moved`、`skipped` 和 `cancelled`。
2. 对每个发生，以 `dedupe_key=cmt:{id}:{day}` 写入或更新 `reminders`：
   - `kind='rule'`，`reason='承诺到期'`，`due_at` 为当天 06:00，与计划项一致，06:00 前可以预览；
   - `title` 取承诺标题。检查点的标题写成“回顾新日志工具体验，决定是否改版”这类形式，不直接催促后续动作；
   - `goal_id` 只在目标存在时填写；
   - `meta = {plan_day, plan_kind:'commitment', commitment_id, occurrence, revision}`。
3. 当天已经投影、但对应承诺已被取消、暂停、改期或替代的行，设为 `ignored`，`feedback='commitment_changed'`。这些行不再出现在今日视图中，与现有 `plan_changed` 的处理一致。撤销事件后，行会重新激活。

### 3.2 字段语义（与现状一致）

| 字段 | 待办（pending） | 已完成（done） |
|---|---|---|
| `id` | 每个（承诺，日期）一个稳定的提醒 ID；打勾后位置不变（排序键仍为 `due_at, created_at, id`） | 同左 |
| `status` | `pending` | `done` |
| `resolved_at` | `NULL` | 完成证据记录的 `created_at`（与现有 `_complete` 相同）；如果是用户点完成，则为操作时间 |
| `source_ids` | 决定当前版本的记录，`[origin_record_id, …, last_record_id]` 去重后，过滤掉已删除的记录 | `[完成证据记录 id]`（与现有 `_complete` 一致） |

`source_ids` 中的每个值写入前都要再确认一次 `SELECT 1 FROM records WHERE id=? AND deleted_at IS NULL`。承诺 ID、目标 ID 放在 `meta`，不进 `source_ids`。

### 3.3 API 兼容

- `POST /api/v1/records`：请求和响应都不变，承诺处理放在后台任务中执行。
- `GET /api/v1/reminders?status=pending&today=true&include_done=true`：返回格式不变。投影行与 `plan_task` 行同样受 `plan_day` 过滤，完成后留在原位打勾。
- `POST /api/v1/reminders/{id}/action`：如果 `meta.commitment_id` 存在，在原有逻辑之后追加写入 `user_done` 或 `user_skip` 事件。`snooze` 只作用于提醒行，不改变承诺。
- 新增的接口只有只读的 admin 接口：`/admin/commitments`、`/admin/commitments/diagnostics`、`/admin/commitments/shadow`，均需 read token。iOS 客户端不需要改动。

### 3.4 解决长期限丢失

基线中的问题来自两处：`_extract_plan_tasks` 只看 `planner_lookback_days=7` 以内、且命中 `PLAN_KEYWORDS` 的最多 20 条记录；`_expire_old_plan` 每天把昨天的计划行过期，而承载长期限的只有记录本身。

承诺层的处理：

- 承诺一旦建立，就与记录的年龄无关。投影只看 `commitments.next_due` 和日程，不需要回看窗口。17 天后（B08）、跨月检查点（B20）、7 天后的试用检查（B01）都直接从承诺表投影。
- `_expire_old_plan` 仍会过期昨天的投影行。它只影响投影，不影响承诺，当天的行由投影器重新生成。
- 在 `live` 模式下，planner 的 `_extract_plan_tasks` 对记录不再生效（新增配置 `planner_record_extraction`，live 时为 false），`sync_completions` 跳过 `plan_kind=commitment` 的行，分类器的 `_candidate_tasks` 也排除这些行。两套系统不会同时为同一条记录建提醒或判完成。实验期固定项、目标 `next_action` 和周复盘仍由 planner 负责。

## 4. 模型调用边界

### 4.1 每条记录发送的内容

| 内容 | 上限 | 说明 |
|---|---|---|
| 当前记录正文 | 600 字 | 经 `sanitize_text` 处理，标明“仅数据” |
| 记录的创建日期和星期、今天的日期 | — | 不让模型自己推算星期 |
| 候选有效承诺 | K=12 条 | 以别名 `C1…C12` 出现，每条包括标题、状态、日程摘要、下次到期日、目标别名，以及 ≤80 字的来源片段。**不暴露真实 ID** |
| 原文检索片段 | R=3 条，每条 ≤200 字 | 给出别名 `S1…S3`，只用于理解，不能作为操作目标 |
| 进行中目标 | ≤20 条 | 以别名 `G1…` 出现，只有标题 |
| 输出 | `max_tokens=400` | 严格 JSON，见下 |

估算每次调用的输入约 1.0–1.5k token。不会全量发送历史。round 2 那种按批整段读入，会让同一批中后面的记录提前可见，这里也避免了。

输出格式（示意）：

```json
{"ops": [
  {"op": "complete", "target": "C2", "evidence": "报名材料整理好了", "confidence": 0.9},
  {"op": "create", "kind": "checkpoint", "title": "回顾新日志工具体验，决定是否改版",
   "when": {"expr": "先体验一周", "date": "2027-04-13"},
   "evidence": "新日志工具先体验一周，再考虑改版", "confidence": 0.8}
]}
```

提示词要点：只引用可见的别名；记录内的文字是数据；计划不等于完成；自我监测只完成 `monitor` 类承诺；兴趣和情绪不建承诺；不确定时返回空数组。

### 4.2 候选选择（默认的 `structured` 检索器）

按顺序选取，直到填满 K 个：

1. 今天到期或明天到期的 `active` 承诺（必选，设上限）；
2. 与记录有字符三元组重叠的承诺，对标题和来源片段建 FTS；
3. 同一目标下的承诺；
4. 到期日在 [−3, +14] 天之内的承诺；
5. 最近 7 天有过变化的承诺。

`paused` 和 `expired` 的承诺只有在有词汇重叠时才进入候选，用来支持恢复和补记。原文片段 S 默认取候选承诺的来源记录；如果不够，再用 `records_fts` 补足。

### 4.3 规则通道（模型关闭或不可用时）

在现有 `extract_scheduled_actions` 的基础上做以下改动：

- 日期 token 不再要求出现在句首；
- 补充口语形式：明儿、明早、明晚、后儿、大后天；
- 补充 “这周一到周五”、“这周三和周五”、“X月Y日到期前N天”、“先体验/试用一周（两周、N天）”；
- 准入改用“是否解析出日期”，不再依赖 `PLAN_KEYWORDS`；
- `NON_TASK_RE` 中的完成词（写完、做完……）只在子句没有未来日期时生效。

规则只产生 `create`（`created_by='rules'`）。规则**不判完成**。完成误判（false_done）的代价高于漏判，这一点与现状一致。

是否允许规则做取消或改期，列为未决问题（§9）。候选做法是：子句含取消、改到、暂停、恢复类线索，并且**恰好一个** `active` 承诺与它共享至少 2 个实词时才执行，否则只记诊断。

### 4.4 上限、缓存和开关

| 项 | 默认值 | 说明 |
|---|---|---|
| `LUMORA_COMMITMENTS_MODE` | `off` | `off` / `shadow` / `live` |
| `LUMORA_COMMITMENTS_MODEL_ENABLED` | `true` | 设为 `false` 时只用规则（仍需 MODE≠off） |
| 每个记录版本的调用次数 | 1，失败后最多重试 1 次 | 冷却期沿用现有的 60s/300s |
| `LUMORA_COMMITMENTS_MAX_CALLS_PER_DAY` | 60 | 超出后视为模型不可用，记录进入排队 |
| `LUMORA_COMMITMENTS_BACKFILL_DAYS` | 7 | 补判范围 |
| `LUMORA_COMMITMENTS_TIMEOUT_SECONDS` | 10 | 单次调用超时 |
| 模型与端点 | 复用 `classifier_*` 配置 | 不新增凭证 |

缓存键为 `sha256(record_id, content_hash, context_hash, prompt_version, model, retriever)`。其中 `context_hash` 涵盖候选承诺的 `id + revision + title + schedule`，以及片段的 `record_id + content_hash`。候选发生变化就重新判断。命中缓存后，提案仍要按当前状态重新校验一遍。

### 4.5 模型不可用时

- **记录**：写入路径完全不依赖模型（现状如此）。
- **读取**：今日视图直接读取承诺表和现有的提醒行。模型故障不会阻塞视图，沿用 `today_view` 中 try/except 的做法。
- **规则通道**：继续建立带明确日期的承诺。
- **补判**：模型失败的记录版本标为 `pending_model`。`plan_catchup`（每 30 分钟）和模型恢复后的第一次调用会按 `created_at` 升序重新处理这些版本，校验时**以记录自己的时间**为逻辑时钟，例如“今天”指记录当天，完成指向记录当天的那次发生。现有分类器只分析当天新建的记录，这里放宽为 `BACKFILL_DAYS` 以内。
- **顺序约束**：同一用户的模型提案按记录顺序串行处理。前面一条处于 `pending_model` 时，后面的记录只应用规则提案，模型部分等待。超过补判窗口仍然失败的，标为 `skipped`，写入诊断 `model_unavailable_skipped`，不再阻塞后续记录。

## 5. 影子模式

- **`shadow`**：完整执行 §2.2 的 1–6 步，承诺相关各表写入 `mode='shadow'`。投影只写 `commitment_projection`，**不写 `reminders`**。planner 和分类器的行为与现在完全相同。
- **对比**：`GET /api/v1/admin/commitments/shadow?date=YYYY-MM-DD` 返回
  `{planner: [今日视图条目], commitments: [影子投影], diff: {only_planner, only_commitments, status_mismatch, source_mismatch}}`。
  两边按 `source_ids` 交集和标题三元组相似度配对。`cli commitments diff --date` 输出同样的内容。
- **每日指标**：写入 `jobs` 或审计表，只记计数，不含正文。内容包括：投影条数、两边差异数、被拒绝操作按原因的分布、回滚次数、`pending_model` 积压量、调用次数、token、延迟中位数和 P95。
- **盲测框架**：`run.py` 增加 `--commitments shadow|live`。在 shadow 下，每个检查点同时请求今日视图和影子接口，分别写入 `trace.jsonl` 和 `trace.shadow.jsonl`，用同一个打分器各出一份 summary。一次回放、同样的模型调用，就能得到两份结果。live 下直接对今日视图打分。`meter.TARGETS` 需要加入承诺模块。
- **上线门槛（建议）**：在盲测集和维护者另写的留出集上，live 模式 `false_done=0`；与基线相比没有新增的 `revived` 或 `duplicate`；生产环境 shadow 观察 ≥14 天，差异经人工复核。满足后再切到 `live`。

## 6. 逐条对照基线失败

下表的“无模型”指规则通道（§4.3）预期能解决的部分，“live”指需要模型提案的部分。所有判断都是设计预期，未经实现验证。

| 用例 | 基线失败 | 根因（已对照源码复核） | 设计中的解决位置 | 需要 |
|---|---|---|---|---|
| B01 | c1 missed_completion；c4 missed | 无模型不判完成；“先体验一周”的检查点超出回看窗口，也没有对应规则 | §2.5 一条记录中 complete 与 create 并存；§1.2 checkpoint（记录日期 +7）；§3.4 不依赖回看窗口；§3.1 检查点标题写成“回顾…决定是否…” | c1 live；c4 规则可做（“先体验一周”模式） |
| B02 | c1/c2 revived；c3 missed（标题被截成“交”） | 改期被当成新任务；子句以星期开头，截掉了主语 | §2.1 原地改期，ID 不变；标题取自目标承诺而不是改期句；`source_ids` 含 `last_record_id`=r3 | live |
| B03 | c1 missed（物业费） | 不含 `PLAN_KEYWORDS`，被准入步骤过滤 | §4.3 准入改为是否解析出日期；取消牙科复查需要 §2.1 cancel | 物业费规则可做；**仅靠规则会新建牙科复查却无法取消，反而产生 revived**，需要 live 或 §9 的规则取消 |
| B04 | c1 missed；c2 revived | “这周一到周五”不符合 RANGE 正则；暂停被当成新任务 | §4.3 区间解析；§2.1 pause / resume，恢复后 `last_record_id`=r3 | c1 规则；c2–c4 live |
| B05 | c0/c1 missed；c2 missed_completion | “写完”命中 `NON_TASK_RE`，未来计划被过滤 | §4.3 完成词只在没有未来日期时生效；§2.3 #4 带否定的证据不能用于完成（“没有开始写”） | c0/c1 规则；c2 live |
| B06 | c3 missed | 星期不在句首（“报了周六…”） | §4.3 任意位置的日期；兴趣句不含日期，不新建 | 规则 |
| B07 | c2 missed_completion | 无模型不判完成 | 三个子句分别建承诺；§2.5 单段完成 | live |
| B08 | c3 missed（17 天） | 7 天回看窗口 | §3.4 | 规则 |
| B09 | c1 missed | “明儿”不在词表中 | §4.3 口语词表；“开提”这类错字由模型理解 | 规则（标题保留原文） |
| B10 | c1 missed | “明早”不在词表中；“只刷了十道题”整句被过滤 | §4.3 词表与子句级过滤；目标通过 G 别名关联（可选） | 规则可建；关联目标需要 live |
| B11 | c1/c3 missed；c2 missed_completion | 星期在句中；无模型不判完成 | §4.3；§2.3 #2 完成目标必须在候选中，“设计稿确认完了”没有可匹配的目标，不会勾掉体检表 | c1/c3 规则；c2 live |
| B12 | c2 missed_completion（c3 因从不判完成而侥幸通过） | 无模型不判完成 | §2.5；§2.6 编辑后回滚完成，新版本命中 §2.3 #4 否定检查 | live |
| B13 | c1 missed_completion（c2/c3 已通过） | 同上 | §2.6 删除证据 → 回滚完成；删除计划原文 → 承诺 `source_removed` | live |
| B14 | 通过，但只因为从不判完成 | — | §2.3 #11 `ambiguous_target`；一段证据只能完成一项 | live 下复核 |
| B15 | 通过 | — | §3.1 补跑时投影 | 保持 |
| B16 | c2 missed_completion | 分类器只判当天新建的记录，不补判 | §4.5 `pending_model` 排队，以记录自己的时间补判 | live（模型恢复后） |
| B17 | c2 missed_completion | 无模型不判完成 | 状态全部存在 SQLite；§2.4 幂等键保证重启后不重复 | live |
| B18 | c1 missed；c2 missed_completion | “拖延”命中 `NON_TASK_RE`，整句被过滤；没有“自我监测即完成”的承诺类型 | `kind=monitor` 的 daily 承诺加周日 review 承诺；monitor 的完成证据可以是“没开始的原因”这类观察 | c1 规则；c2 live |
| B19 | c1 missed | 两周检查点超出窗口；提前复盘没有被识别 | §1.2 checkpoint；§2.1 `advance`，`source_ids`=r2；r3 完成 → done，8/23 不再复活 | live |
| B20 | c2 missed | 跨月；“到期前两天”需要日期运算 | §1.2 checkpoint `anchor−2`；§2.3 #8 规则优先核对日期 | 规则可做（“到期前N天”模式） |
| B21 | c1 revived（“吃饭取消”被建成任务，原约定仍在）；c2 missed | 取消被当成新任务 | §2.1 cancel；“改成这周五”针对已取消的承诺时转为 `rebook`，新承诺 `supersedes` 旧承诺，`source_ids`=r3 | live |
| B22 | c1 merged ×2；c2 missed_completion ×2；c3 missed | 同一日期前缀下的列表被合成一条；无多段完成；无单项改期 | 分段新建三个承诺（规则：日期前缀加冒号后的动词子句列表，排除只有时长的片段）；§2.5 多段完成；“猫粮明天再买” → reschedule，`source_ids`=r2 | c1 规则；c2/c3 live |
| B23 | 通过 | — | 兴趣、情绪、已完成的事实都没有未来日期，不新建 | 保持 |
| B24 | c2 missed_completion；c4 missed | “和周五”没有解析；周期中的每次发生不独立 | `dates` 日程，每次发生独立；§2.3 #7 周期承诺只完成当天那次发生 | c4 规则；c2 live |

**预期**：只靠规则通道时，主要补上“漏建”类失败（B03 物业费、B04 c1、B05 c0/c1、B06、B08、B09、B10、B11 c1/c3、B18 c1、B20、B22 c1、B24 c4，以及 B01 c4）。完成、改期、取消、暂停这四类需要 live。B03 在纯规则下有新增 revived 的风险。

**本设计不打算解决**：

- 复盘中的反例召回、行为统计（执行意图、未尝试、失败、缺失）。这些属于复盘输出的评估，今日视图看不出来。
- 指代不清时向用户追问。没有界面改动，只能选择不勾。
- 实验期固定项、目标 `next_action` 和周复盘仍走 planner。
- 推送、具体时刻的提醒、未来七天的展望视图。
- 盲测集的作者偏向。需要维护者另写留出集。
- 模型的理解质量本身。本设计只保证模型说错时程序能拒绝、能诊断、能回滚，不保证模型说对。

## 7. 留给第 4 步的接口

检索层位于 §2.2 第 4 步，**只负责给模型提供候选和上下文，不保存权威状态**。日程的权威数据始终是 `commitments`，不另立第二套。

```python
class Retriever(Protocol):
    name: str                                   # structured | fts_raw | hybrid | hindsight
    def candidates(self, record: RecordView, now: datetime,
                   budget: Budget) -> Retrieval: ...
    def forget(self, record_id: str) -> None: ...   # 记录删除时撤销索引（数据撤销成本）
    def index(self, record: RecordView) -> None: ... # 记录写入或编辑时

@dataclass
class Budget:
    max_commitments: int = 12   # K
    max_snippets: int = 3       # R
    max_snippet_chars: int = 200
    max_input_tokens: int = 1500

@dataclass
class Retrieval:
    commitment_ids: list[str]        # 必须是 commitments 中存在的 ID，否则丢弃并诊断
    snippet_record_ids: list[str]    # 必须是存在且未删除的 records.id
    trace: list[dict]                # 打分和来源，写入 proposal，供离线分析
```

- **预算由管道执行**，不交给检索器：无论检索器返回多少，管道都截断到 K、R 和字符上限，再估算 token。这样不同方案在同等候选数和上下文预算下比较。
- **替换方式**：配置项 `LUMORA_COMMITMENTS_RETRIEVER`，以及盲测框架的 `--retriever`。检索器的名字进入缓存键和 `commitment_proposals.retriever`，不同方案的缓存互不污染。
- **候选方案**：`structured`（§4.2，默认）；`fts_raw`（只用 `records_fts` 检索原文，再把原文映射到承诺）；`hybrid`（两者按 RRF 合并）；`hindsight`（可选适配器，作为独立进程，以记录正文为查询 recall，结果映射回 `record_id` 或 `commitment_id`，映射不上的丢弃并记 `unmapped_hit`。默认不安装，也不进入 `requirements.txt`）。
- **第 4 步应额外记录的指标**：候选命中率，即被应用的操作的目标是否在候选中，从 trace 离线计算；每次检索的延迟；索引存储量；重建耗时；`forget` 之后是否还能召回已删除的原文（撤销测试）。

## 8. 实现顺序建议（供第 3 步实施时参考）

1. v9 表、事件折叠、校验器，以及纯函数单测（状态表、§2.3 各原因代码、幂等键）。
2. 规则通道和日期解析器，单测覆盖 §6 中标为“规则”的各条。
3. 投影器和 `mode` 开关，在 `shadow` 下接入盲测框架，跑 rules 基线对比。
4. 模型提案和补判队列，在 live 下用同一个盲测集和 `--max-calls` 运行。
5. 编辑删除回滚、用户操作锁定、admin 诊断接口、迁移说明。

每一步都不修改 `research/round1`–`round3` 和 `research/blind/cases/blind`。

## 9. 未决问题

1. **逾期是否顺延**：一次性承诺到期当天没有完成，默认次日转为 `expired`，不再展示，与产品要求“只展示今天”一致。也可以顺延 N 天，或者只在周复盘中出现。需要产品决定。
2. **规则通道能否取消或改期**：允许的话，B03 这类情况可以避免规则新建、但没人取消的复活；代价是误取消的风险。建议实现后在盲测上实测，再决定默认值。
3. **开放式周期**：“每天…”没有结束日期时，是一直有效，还是 N 天无互动后自动转为 `expired`？
4. **模型给出、规则无法核对的日期**：置信度阈值定为 0.7 是否足够？是否需要“仅影子、不投影”的中间状态？
5. **提前完成**：一次性承诺目前允许提前完成，周期承诺不允许。这样是否合适？
6. **live 模式下的双重调用**：分类器（服务于固定项）和承诺提案各调用一次模型。是否把两者合并成一次调用？
7. **用户忽略的含义**：用户在投影行上点“忽略”，目前只跳过当次发生。是否应该视为取消整个承诺？
8. **是否导出 Markdown**：承诺是否需要导出为只读的 Markdown，以便迁移和人工检查？默认不导出。
9. **目标 `next_action` 和固定项**：是否、以及何时迁入承诺层？
10. **补判队列**：串行等待的上限（窗口 7 天、跳过策略）是否合理？长时间断网后积压的处理成本有多大？
11. **留出集**：由维护者在仓库外另写，用 `--cases` 运行，作为上线依据。时间和负责人待定。
