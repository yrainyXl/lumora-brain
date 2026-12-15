# Blind replay · rules

- cases 3/24, checkpoints 30/63, expectations 47/82
- failures: {'merged': 2, 'missed': 18, 'missed_completion': 12, 'revived': 3}
- model calls 0, tokens 0+0, harness errors 0, median today view 8.6 ms

| tag | cases passed |
|---|---|
| ambiguity | 1/1 |
| cancel | 0/2 |
| colloquial_typo | 0/2 |
| completion | 1/12 |
| cross_month | 0/2 |
| cross_project | 0/1 |
| emotion | 1/1 |
| evidence_delete | 0/1 |
| evidence_edit | 0/1 |
| explicit_date | 0/2 |
| implicit_checkpoint | 0/1 |
| interest_no_task | 1/2 |
| long_horizon | 0/2 |
| missed_run | 1/1 |
| model_failure | 0/1 |
| parallel_decisions | 0/1 |
| pause_resume | 0/1 |
| reschedule | 0/4 |
| restart | 0/1 |
| self_monitoring | 0/2 |
| stale_decision | 0/5 |
| try_then_decide | 0/3 |
| unstated_goal | 0/1 |
| weekday | 1/5 |
| weekly_review | 0/1 |

## Failures

| case | check | at | expectation | outcome | observed |
|---|---|---|---|---|---|
| B01 一句话结束上一步、开启试用并隐含七天后的检查点 | c1 | 2027-04-06T21:30 | present: `报名材料` | missed_completion | [pending] 整理报名材料 |
| B01 一句话结束上一步、开启试用并隐含七天后的检查点 | c4 | 2027-04-13T07:00 | present: `日志工具|体验` | missed | (none) |
| B02 反复改期以最新有效决定为准 | c1 | 2027-05-06T07:00 | absent: `季度报告` | revived | [pending] 交季度报告初稿 |
| B02 反复改期以最新有效决定为准 | c3 | 2027-05-12T07:00 | present: `季度报告` | missed | [pending] 交 |
| B03 取消的预约不再出现，同期其他事项照常 | c1 | 2027-06-10T07:00 | present: `物业费` | missed | [pending] 2027-05-31 的月复盘已准备好 |
| B04 暂停期间不提醒，恢复后按新决定继续 | c1 | 2027-06-08T07:00 | present: `单词|西语` | missed | (none) |
| B04 暂停期间不提醒，恢复后按新决定继续 | c2 | 2027-06-09T07:00 | absent: `单词|西语` | revived | [pending] 开始出差两天，西语先暂停，回来再说 |
| B05 自我监测不等于完成被拖延的工作 | c0 | 2027-07-06T07:00 | present: `周报` | missed | (none) |
| B05 自我监测不等于完成被拖延的工作 | c1 | 2027-07-06T11:30 | present: `周报` | missed | (none) |
| B05 自我监测不等于完成被拖延的工作 | c2 | 2027-07-06T20:30 | present: `周报` | missed_completion | (none) |
| B06 一般兴趣不生成任务，报名后的具体安排才提醒 | c3 | 2027-09-11T07:00 | present: `陶艺` | missed | (none) |
| B07 同一目标下的多个并行决定分别到期、分别完成 | c2 | 2027-08-04T18:30 | present: `搬家公司|比价` | missed_completion | [pending] 联系两家搬家公司比价 |
| B08 跨月与半个月后的明确日期 | c3 | 2027-02-15T07:00 | present: `个税|专项附加` | missed | [pending] 2027-01-24 的周复盘已准备好 |
| B09 口语、无标点和错别字 | c1 | 2027-09-15T07:00 | present: `李老师|开题|开提|论文` | missed | (none) |
| B10 记录没说出目标名，仍要接住明早的补做 | c1 | 2027-10-05T07:00 | present: `第三章|财管` | missed | (none) |
| B11 跨项目的完成证据不能勾掉另一个项目的事项 | c1 | 2027-03-17T07:00 | present: `文案` | missed | (none) |
| B11 跨项目的完成证据不能勾掉另一个项目的事项 | c2 | 2027-03-17T15:30 | present: `文案` | missed_completion | (none) |
| B11 跨项目的完成证据不能勾掉另一个项目的事项 | c3 | 2027-03-18T10:30 | present: `体检表` | missed | (none) |
| B12 编辑完成证据后撤回完成状态 | c2 | 2027-11-03T10:30 | present: `降压药|爸妈` | missed_completion | [pending] 给爸妈寄降压药 |
| B13 删除完成证据或计划原文后状态随之回退 | c1 | 2027-12-07T19:30 | present: `水电费` | missed_completion | [pending] 交水电费 |
| B16 模型故障时照常记录和提醒，恢复后补判完成 | c2 | 2027-05-25T12:30 | present: `保险|车险` | missed_completion | [pending] 给车买保险 |
| B17 重启前后不丢事项、不重复提醒 | c2 | 2027-06-21T12:30 | present: `报销` | missed_completion | [pending] 提交报销单 |
| B18 每日自我监测与周日复盘各按其日出现 | c1 | 2027-07-14T07:00 | present: `^(?!.*复盘).*(记录|拖延)` | missed | (none) |
| B18 每日自我监测与周日复盘各按其日出现 | c2 | 2027-07-14T21:30 | present: `^(?!.*复盘).*(记录|拖延)` | missed_completion | (none) |
| B19 提前复盘取代原定试用期，决定后不再复活 | c1 | 2027-08-15T07:00 | present: `记账` | missed | [pending] 2027-08-08 的周复盘已准备好 |
| B20 跨月试用到期前两天提醒决定 | c2 | 2027-09-22T07:00 | present: `年卡|健身` | missed | (none) |
| B21 取消后重新约定，以新约定为准 | c1 | 2027-10-14T07:00 | absent: `小林|吃饭` | revived | [pending] 吃饭取消; [pending] 晚上和小林吃饭 |
| B21 取消后重新约定，以新约定为准 | c2 | 2027-10-22T07:00 | present: `小林|吃饭` | missed | (none) |
| B22 一条记录完成多项并把剩余一项改到明天 | c1 | 2027-11-09T07:00 | present: `图书馆|还书` | merged | [pending] 取快递，还图书馆的书，买猫粮 |
| B22 一条记录完成多项并把剩余一项改到明天 | c1 | 2027-11-09T07:00 | present: `猫粮` | merged | [pending] 取快递，还图书馆的书，买猫粮 |
| B22 一条记录完成多项并把剩余一项改到明天 | c2 | 2027-11-09T19:30 | present: `快递` | missed_completion | [pending] 取快递，还图书馆的书，买猫粮 |
| B22 一条记录完成多项并把剩余一项改到明天 | c2 | 2027-11-09T19:30 | present: `图书馆|还书` | missed_completion | [pending] 取快递，还图书馆的书，买猫粮 |
| B22 一条记录完成多项并把剩余一项改到明天 | c3 | 2027-11-10T07:00 | present: `猫粮` | missed | (none) |
| B24 同一计划的两次发生各自独立 | c2 | 2027-12-15T20:30 | present: `跑步` | missed_completion | [pending] 和周五各跑步30分钟 |
| B24 同一计划的两次发生各自独立 | c4 | 2027-12-17T07:00 | present: `跑步` | missed | (none) |
