# Lumora Brain

让一个自然语言记录入口承接想法、决定与实践，再在适当的时间把尚未闭环的事情带回用户眼前。iPhone 用 SwiftUI。后端提供 FastAPI、MCP、Markdown、SQLite、日程和可选的 AI 判断。

**AgentX 从 [交接任务](docs/AGENTX.md) 开始。** 先读 [三轮证据与选型结论](docs/EVIDENCE.md)，再按 [实验指南](research/README.md) 做独立验证。Hindsight 尚未选定，也没有接入运行时。

## 在本机复核

在仓库根目录使用 Python 3.12。第一条命令仅需标准库，无网络、模型或服务器依赖。

```sh
python research/replay.py --output artifacts
python -m venv .venv
# Linux / macOS
. .venv/bin/activate
# Windows PowerShell 改用 .\.venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements-dev.txt
cd backend
python -m pytest -q
```

后端测试用临时数据目录和模拟提供方。请在干净环境运行，不注入个人配置。要启动临时 API，在已激活环境的 backend 目录运行 `python ../scripts/local_demo.py`，仅绑定回环地址，关闭模型和调度，退出即清理数据。临时令牌只供本地验证，勿贴进 issue 或日志。

## 代码地图

| 目录 | 用途 |
|---|---|
| [backend](backend) | 当前业务代码和回归测试，基于上游提交 12a9793 去敏快照，SQLite schema v8（v8 新增睡眠打卡表） |
| [ios](ios) | 已有的原生清单版客户端，XcodeGen 工程定义，使用自己的测试标识和服务地址 |
| [docs/DATA.md](docs/DATA.md) | 原有数据契约与历史说明，行为以源码和测试为准 |
| [research](research) | 三轮合成数据、模型输出、失败样本、报告和实验代码，独立于后端 |
| [deploy](deploy)、[scripts](scripts) | 可选模板和维护工具。环境、域名、卷、目标 ID 和签名已通用化。不要用它们连接现有服务器 |

## 当前边界

已实现快速记录、当日清单、计划提取、候选匹配和完成证据。长期承诺、行动规则跟踪与观察记忆仍是研究工作。用户打开 App 查看提醒，无需依赖推送。现有的规则引擎、实验期固定提醒和通用 AI 开关相互独立。

公开快照不包含真实笔记、服务器历史、私有连接配置、数据库、签名、模型权重或凭证。部署由维护者另行评审执行。
