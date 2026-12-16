# 独立复核与新实验

## 无网络回放

仓库根执行 `python -X utf8 research/replay.py --output artifacts`。只依赖标准库，临时复制归档，重新生成 HTML 和 CSV，校验第二、三轮 540 条语料一致、第一轮十组 SQLite 回放及报告行数。直接在浏览器打开 artifacts 内的 HTML 可展开证据。回放使用已保存的模型输出，第二、三轮沿用原人工判分。改代码后评估新输出需要重新判分，禁止把旧报告中的预设分数当作新结果。

| 入口 | 数据与代码 |
|---|---|
| [第一轮](round1) | cases.py、prepare.py、prompt.txt、recent.out、mem.out、replay.py、timeline.py。trigger.json 是独立 AgentOS 模块记录。trigger.cjs 另需上游编译好的 manager.js。 |
| [第二轮](round2) | events.json 原文；cases.py 负责生成时间切片；testmem.py、testhi.py、raw.py；track.py 和 idtest.py 为 SQLite 离线原型。 |
| [第三轮](round3) | trial.py 写入、隔离检索、整合、反思；rank.py 重排；judge.py 组合问答；state*.json 是截面；mergedRanswers.json 和 mergedRhits.json 是完整组合；before.py 无整合对照；extra.py 和 judgeExtra.py 补测。 |

## 第四轮盲测回放

[blind](blind) 是固定时钟、通过真实 API 回放的新盲测集和框架，与上面三轮的历史回归分开。`python research/blind/run.py` 无需模型即可运行，详见其 README。

## 重新调用模型

线上环境无关。请在自己的临时目录复制实验文件，用独立 Python 环境、全新 bank、独立凭证和调用预算。实验脚本按所在目录运行，可能覆盖同名结果。不要复用历史 judgecache.json、rankcache.json、已有数据库和旧答案；不要提交新生成的个人数据。部分原始脚本导入时即运行。先走离线流程。

- 参考环境为 Python 3.12，第三轮安装 `python -m pip install "hindsight-api-slim[embedded-db]==1.3.2" numpy onnxruntime tokenizers`。Mem0 另建环境使用 mem0ai==2.2.1 和 fastembed，BM25 需 Qdrant/bm25 的 english.txt 放在 bm/。旧实验的独立代理、系统路径、私有模型端点和权重不随仓库分发。
- 在自己的环境中设置 `LAB_BASE_URL`（含 /v1）、`LAB_API_KEY`、`LAB_MODEL`。历史模型为 DeepSeek Flash。直接调用的问答 temperature=0，支持关闭思考的提供方可设 `LAB_NO_THINKING=1`。Hindsight 的 provider 使用 deepseek。自行核对该版本服务的模型名称、工具调用与 JSON 兼容性。
- 嵌入需要兼容 OpenAI embeddings API 的独立服务，设置 `LAB_EMBED_URL`（含 /v1）、`LAB_EMBED_KEY`、`LAB_EMBED_MODEL`。同一网关同时提供两者时可以共用端点。原实验用 Xenova/bge-small-zh-v1.5 量化模型，512 维、CLS、L2 归一。勿向外部嵌入服务发送聊天密钥。DeepSeek 聊天端点本身不提供本实验的本地嵌入。
- 重排需要 [Xenova/bge-reranker-base](https://huggingface.co/Xenova/bge-reranker-base) 的 tokenizer.json 与 onnx/model_quantized.onnx，放到工作副本，后者命名为 model.onnx。原 ONNX SHA256 为 DD98F3E67837D23210A6B7550C08CCED4F61845B940AC45BE3565840A10F3244。
- 第三轮切到干净工作副本，确认预算后可运行 `python trial.py 0 30 merge reflect`、`python rank.py`、`python judge.py event eventR scoped scopedR merged mergedR`。补测用 `python before.py`、`python extra.py`、`python judgeExtra.py`。wide.py 要求相邻目录 round2 中的 hifacts.json。全量整合可能很贵，建议在单独空库先进行小样本测试。历史用量限制由当时的私有代理实施，公开脚本不包含该代理，务必在自己的提供方或网关设置预算。
- 这些命令是研究代码入口，去除私人连接后的网络路径未在另一台机器实测。完全独立重做时，可只用 events.json、cases.py 的 queries 和 rubric.py，复用同一时间边界并自行编写适配层。给模型看当时已有的证据，评分时才读取 rubric。替换模型、提示词、候选预算、日期元数据或检索范围需记录差异。

已知样本曾用于优化，下一轮必须把新盲测与这组历史回归分开。
