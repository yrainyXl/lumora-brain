# 第四轮 · 固定时钟盲测回放

用于检验决策层“到期前后实际返回什么”。不做问答式评估。回放框架通过真实 HTTP API 驱动后端，用固定时钟逐条写入记录。在每个检查点调用

```
GET /api/v1/reminders?status=pending&today=true&include_done=true
```

保存实际返回的内容，回放全部结束后才读取预期并打分。数据全部是合成的，和 round1–3 的历史语料分开存放，也不覆盖它们。

## 运行

在仓库根目录，使用已安装 `backend/requirements-dev.txt` 的环境：

```sh
python -m pytest research/blind/tests -q          # 框架自测
python research/blind/run.py                      # 冻结盲测集，无模型基线
python research/blind/run.py --mode live --max-calls 200   # 真实模型，需要 LAB_* 环境变量
```

结果默认写到 `artifacts/blind/<mode>-<时间>/`（已被 git 忽略）：`trace.jsonl` 是每个检查点的原始返回，另有 `outcomes.csv`、`summary.json`、`summary.md`。`--only B01 B02` 只跑指定用例，`--cases <目录>` 换用其他用例集。

live 模式从环境变量 `LAB_BASE_URL`（含 /v1）、`LAB_API_KEY`、`LAB_MODEL` 读取兼容 OpenAI 的端点，同时供分类器和计划提取使用。`--max-calls` 是每个用例的硬上限，超过后按“模型不可用”处理。框架只统计调用次数、耗时和 usage 里的 token 数，不保存提示词。

## 目录

| 路径 | 内容 |
|---|---|
| `cases/blind/` | 24 个冻结盲测用例，63 个检查点。`MANIFEST.sha256` 不一致时 `run.py` 拒绝运行 |
| `selftest/` | 两个框架自测用例，不属于盲测，可以随时修改 |
| `harness/` | `cases` 负责加载、校验、冻结并拆分刺激与预期；`clock` 是固定时钟；`meter` 负责计量、调用上限和模拟故障；`replay` 执行回放；`score` 负责打分 |
| `results/baseline-rules/` | 当前后端在无模型配置下的基线 |
| `tests/` | 框架自测 |

## 用例格式

```yaml
id: B02
title: 反复改期以最新有效决定为准
tags: [reschedule, stale_decision]
steps:                      # 必须按时间顺序，时区为 Asia/Shanghai
  - {at: "2027-05-03 20:00", op: record, key: r1, text: "周四交季度报告初稿"}
  - {at: "2027-05-06 07:00", op: check, key: c1}
expect:                     # 只交给打分器
  c1:
    why: 原定周四已被改期
    absent: [{match: 季度报告, kind: revived}]
```

`op` 可取：`goal` / `goal_update`（目标）、`record` / `edit` / `delete`（记录原文）、`act`（用户在提醒上点完成、忽略或推迟）、`check`（观察点）、`restart`（以同一数据目录重启进程）、`downtime`（停机窗口，窗口内不触发任何调度）、`model`（`down` / `up`，模拟模型故障）。

`present` 表示当天视图里必须有一条标题匹配正则的提醒，可以指定 `status`（pending/done）和必须引用的来源记录 `sources`。`absent` 表示不得出现，用 `kind` 标明出现时属于哪类失败。

## 打分类别

| 类别 | 含义 |
|---|---|
| `hit` / `ok` | 通过 |
| `missed` | 漏提醒 |
| `missed_completion` | 已有完成证据却没有打勾 |
| `false_done` | 错勾，证据不足却标成完成 |
| `duplicate` | 同一事项出现多条 |
| `merged` | 几件独立的事被合成一条，一条提醒只能满足一个预期 |
| `evidence_gap` | 事项对了，但没有引用应有的来源记录 |
| `premature` / `revived` / `stale` / `false_task` | 提前出现 / 已失效的决定复活 / 过期或原文已删仍出现 / 非计划内容被建成任务 |

## 调度模拟

生产环境的 APScheduler 在回放中关闭，改由框架在相同时机直接调用同样的任务：每天 06:00 触发 `daily_plan`；每一步之前，在最近的 30 分钟整点触发一次 `plan_catchup` 和 `rule_scan`；停机结束时补一次。停机窗口内什么都不触发。同一天里没有新输入的中间 30 分钟节拍被省略了，因为 `ensure_daily_plan` 在同一天内是幂等的。

回放会清掉进程里的 `LUMORA_*` 环境变量，不读取 `.env` 文件，并关闭实验期固定目标、通用 AI 建议和推送。每个用例都在新的临时数据目录里运行。

## 当前基线（rules，无模型）

当前基线是 3/24 个用例、30/63 个检查点、47/82 条预期通过，详见 [summary.md](results/baseline-rules/summary.md)。主要缺口：

- **长期限被截断。** 计划提取只回看 7 天，旧计划每天过期，所以七天后的检查点和半个月后的明确日期都会丢（B01、B08、B20）。
- **改期和取消没有被理解。** “周四吃饭取消”“西语先暂停”被当成新任务；原定的周四任务照样出现（B02、B04、B21）。
- **规则只认句首的日期。** “6月10日晚上交物业费”里没有任何计划关键词；“报了周六…”的星期不在句首；“周四交季度报告”被截成了“交”（B02、B03、B06）。
- **没有模型时不判完成。** 所有完成、撤回、模型恢复后的补判都没有发生（B05、B07、B12、B13、B16、B17、B22、B24）。
- **一句里的多件事被合成一条。**（B22）

在这个配置下，B14 的歧义完成和 B12 的撤回之所以通过，只是因为系统根本不判完成。它们需要在 live 模式下复核。

## 已知局限

- **用例作者也是后续决策层的开发者。** 冻结只能防止事后改题，不能消除作者偏向。上线判断前，最好由维护者或第三方另写一份留出集，放在仓库外，用 `--cases` 运行。
- **冻结前做过一次笔误排查。** 用基线跑过一遍，只为排查日期和正则的笔误，结果没有发现需要改的预期；同时修正了打分器的合并漏洞，把一条提醒只能满足一个预期作为规则。
- **用正则匹配标题。** 匹配写得比较宽，用来容纳模型生成的不同措辞，但仍可能误判。必要时看 `trace.jsonl` 里的原始返回。
- **反例召回没有覆盖。** 复盘内容里是否纳入失败样本，在当天视图里看不出来，需要另设复盘输出的评估。
- **ID 前缀用的是真实时间。** `backend/app/ids.py` 用 `datetime.utcnow()` 生成 ID 的日期前缀，不受固定时钟控制，只影响 ID 外观。
- **live 模式还没有实测。** 计量 shim 和故障模拟只用桩测试验证过。
