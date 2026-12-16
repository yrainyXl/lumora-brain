# DATA — 数据权威方向、同步与冲突处理

日期：2026-12-13 · 对应方案 §6.3 / §16

## 1. 权威方向（已修正）

| 数据 | 权威来源 | SQLite 角色 |
|---|---|---|
| 记录正文 / 标题 / 标签 / 目标关联 | **Markdown**（`records/`） | 索引、修订历史、FTS、关联 |
| 目标文档 | **Markdown**（`goals/`，标题 / 背景 / 下一步 / 状态） | 索引、进展历史、关联、调度字段 |
| 复盘正文 | **Markdown**（`reviews/`） | 索引、状态、统计、AI 草稿 |
| 提醒 / 调度 / 设备 / AI 运行状态 | — | **SQLite 权威** |
| 睡眠打卡（`sleep_sessions`，v8） | — | **SQLite 权威**，不写 Markdown，不进 AI（见 [SLEEP.md](SLEEP.md)） |

写路径永远先写 Markdown（临时文件 + `fsync` + `os.replace` 原子替换），
再更新 SQLite 索引；数据库不会用自身内容覆盖外部编辑。

## 2. 文件格式

### 记录

```markdown
---
id: "rec_..."
type: "record"
created_at: "2026-12-13T10:00:00Z"
updated_at: "2026-12-13T10:00:00Z"
occurred_at: "..."
source: "api"
title: "标题"
tags: ["标签"]
goal_id: null
revision: 1
deleted: false
content_hash: "<正文 sha256>"
---

正文（可自由编辑）
```

### 目标

Front Matter 保存 `id / goal_type / status / review_cycle_days / last_reviewed_at /
last_progress_at / target_date / created_at / updated_at / revision`；
正文的 `# 标题`、`## 背景与目的`、`## 下一步行动` 为权威内容。
`## 关联记录`、`## 历史进展` 由系统根据 SQLite 关联生成（外部编辑这些段落会被重建覆盖）。

### 复盘

Front Matter 保存 `id / period_type / period_start / period_end / status / confirmed_at /
revision`；正文整体为权威 `content_md`。

## 3. 写入路径与冲突保护

### 记录创建

1. 生成 id，渲染 Markdown，原子写入文件；
2. 插入 SQLite 索引（含 `file_hash`）并更新 FTS；
3. 若索引失败，文件仍保留，`reindex` 会把它导入。

### 记录编辑（PATCH）

- 若文件自上次索引后被外部修改：
  - 未携带 `If-Match` → **409 Conflict**，返回当前文件内容与 ETag，文件不动；
  - `If-Match` 等于当前文件哈希 → 先把外部版本作为修订快照导入，再应用编辑；
  - 其他值 → 409。
- 无外部修改时：携带错误 `If-Match` → 409；未携带则正常编辑。
- 成功后：写新 Markdown（revision+1），快照旧内容到 `record_revisions`，再更新索引/FTS。

### 目标 / 复盘

- 任何写入前先比对 `file_hash`，发现外部编辑即导入（目标会写入 `goal_updates`
  的 `import` 记录，并快照到 `doc_revisions`），再应用本次修改；
- 因此不会出现“数据库把外部编辑覆盖掉且无痕迹”。

### 删除

Markdown 保留正文并标记 `deleted: true`；SQLite 软删除并移出 FTS。历史不丢失。

## 4. 读取路径

- 读取时优先解析 Markdown；若文件哈希与索引不一致，先导入再返回；
- 文件缺失：返回索引副本，`content_source = "index-missing"`，带 warning，**不删除记录**；
- 文件损坏（YAML 非法）：返回索引副本，`content_source = "index-corrupt"`，文件保持原样；
- 编辑损坏文件：409，要求先修复文件。

## 5. 同步与重建

| 操作 | 行为 |
|---|---|
| 定时同步 | APScheduler 每 300 秒 `sync_all`：扫描 Markdown → 导入变更 → 重建 FTS |
| 手动 `reindex` | 同上，立即执行；**只从 Markdown 导入，不反向写文件** |
| `verify` | 只读报告：损坏文件、未索引文件、待同步文件、缺失文件、FTS 行数 |
| 空索引恢复 | 删除 SQLite 记录后 `reindex` 可从 Markdown 完整恢复 |

外部编辑后最多 5 分钟进入索引；需要立即检索时可调用 `reindex`。

## 6. 异常矩阵

| 场景 | 处理 | 是否丢内容 |
|---|---|---|
| 写文件后、写库前崩溃 | 文件保留，`reindex` 导入并补修订 | 否 |
| 写库后、返回前崩溃 | 文件与索引一致 | 否 |
| 外部编辑记录正文 | 读取/同步时导入，旧值进 `record_revisions` | 否 |
| 外部编辑目标正文 | 同步导入到 `background` / `next_action`，旧值进 `doc_revisions` | 否 |
| 外部编辑复盘正文 | 同步导入 `content_md`，旧值进 `doc_revisions` | 否 |
| 文件损坏 | 报告 + 保留文件；读取回退索引副本 | 否（文件不动） |
| 文件缺失 | 报告 + 保留索引；读取回退索引副本 | 否（数据库副本仍在） |
| 并发编辑冲突 | 409 + 当前内容/ETag；带 `If-Match` 可显式覆盖 | 否（旧值快照） |

## 7. 历史与关联

- 记录：`record_revisions`（每次更新/导入前的完整旧版本）
- 目标/复盘：`doc_revisions`（JSON 快照，含导入与确认/跳过）
- 目标进展：`goal_updates`；记录关联：`goal_links`
- 所有导入与冲突处理写入 `audit_log`（不含正文）

## 8. §6.3 对照

| 要求 | 实现 | 结论 |
|---|---|---|
| Markdown 为知识权威 | 记录/目标/复盘正文均以文件为准 | 符合 |
| SQLite 管理提醒/调度/索引/关联/状态 | 是 | 符合 |
| 服务层统一读写 | REST 与 MCP 共用 service 层，不暴露路径/无 shell | 符合 |
| 写入中断处理 | 原子文件写 + 事务索引 + 可恢复导入 | 符合 |
| 索引重建 | 从 Markdown 重建 SQLite + FTS，单向导入 | 符合 |
| 数据一致性 | `verify` 检测；`sync_all` 修复 | 符合 |

已知限制：

- 目标的 `## 关联记录` / `## 历史进展` 是派生内容，手工修改会被重建；
- AI 复盘草稿（`ai_draft_md`）只存 SQLite，不写 Markdown，需用户确认后才进入正文；
- 外部编辑到可检索之间存在 ≤300 秒同步窗口。

## 9. 当前核查结果（生产空库）

```text
schema_version=2; records/goals/reviews 均有 file_hash；doc_revisions 存在
counts: records=0 goals=0 reminders=0 reviews=0 devices=0 ai_suggestions=0
verify: ok=true, authority=markdown, fts_rows=0
```

## 10. 备份与恢复

备份继续包含 **SQLite 快照 + Markdown 树**（SHA-256 + manifest）。
恢复后即使索引被清空，也可从 Markdown 完整重建；已在隔离测试中验证
（备份 → 恢复 → 清空索引 → `sync_all` → 正文恢复）。

## 11. 运行时命令

```bash
cd /opt/lumora/app/deploy
docker compose exec -T brain python -m app.cli verify
docker compose exec -T brain python -m app.cli reindex   # 从 Markdown 导入
docker compose exec -T brain python -m app.cli status
curl -H "Authorization: Bearer <READ_TOKEN>" http://127.0.0.1:8021/api/v1/admin/verify
```

## 12. 计划与完成缓存（运行时状态）

- `plan_extractions(record_id, local_date, content_hash)`：只缓存周计划提取结果，不存正文。
- `task_completions(reminder_id, record_id, content_hash, evidence)`：今日任务完成证据；
  编辑/删除记录会撤销并重算。
- 旧晚间提醒仅通过 `meta.superseded=true` 隐藏，原始行与内容保留。

## 13. 记录分类缓存（运行时状态）

- 表：`record_classifications`，主键 `(record_id, local_date)`，并保存 `content_hash`。
- 仅保存标签、置信度、证据片段、模型与状态；不保存记录正文。
- 缓存命中条件：同记录、同内容版本、同日期且 `status=ok`。
- 编辑记录 → 内容哈希变化 → 重新分类；删除记录 → 缓存行删除。
- 模型错误/超时会写 `status=error`，60 秒内不重复调用；**不用于关闭提醒**。
- 仅在实践期（12/14–12/20 Asia/Shanghai）分析**当天新建**记录，且只发送单条记录的必要片段。
- 只分析 `source ∈ {api, ios, mcp}`；codex/notion/system 永不发送。
- 疑似密钥整条跳过；邮箱/手机号/身份证号发送前脱敏；记录原文不被修改。
- 模型 `deepseek-flash`，`thinking` 关闭，严格 JSON。
