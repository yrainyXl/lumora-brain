from cases import *
from rubric import expected
from html import escape as esc
import csv,zipfile,hashlib
def load(f):return json.loads(Path(f+'.json').read_text(encoding='utf8'))
names={'hi':'上轮合并写入 · 原生','event':'逐事件','eventR':'逐事件＋重排','scoped':'逐事件＋项目标签','scopedR':'逐事件＋项目标签＋重排','merged':'逐事件＋项目标签＋整合优先','mergedR':'完整组合 · 整合优先＋重排','factR':'补测 · 上轮事实全量重排','wideR':'补测 · 项目内全部事件重排','dualR':'补测 · 项目内事件和观察全量重排'}
allq=set(range(1,19))
passes={'hi':{16},'event':set(),'eventR':{2,5,16},'scoped':{15,17},'scopedR':{15,16},'merged':allq-{13,14},'mergedR':allq,'factR':allq-{13,17},'wideR':allq-{13,17},'dualR':allq-{13,17}}
ans={t:load(t+'answers') for t in names}
hits={t:load(t+'hits') for t in names}
rows=[(day(3*b+2),q) for b,qs in queries.items() for q in qs]
agenda={1,2,4,5,6,7,8,9,10}
s="""<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>第三轮 · Hindsight 验证</title><style>
body{background:#f4f6f3;color:#1c3739;font:16px/1.7 system-ui;max-width:1060px;margin:auto;padding:4vw}section,details,header{background:white;padding:16px 22px;border-radius:14px;margin:10px 0;overflow:auto}header{background:#123c40;color:white;padding:25px}small{color:#95dec3;letter-spacing:.13em}h1,h2{line-height:1.35}h2{margin:1.8em 0 .6em}table{border-collapse:collapse;width:100%;text-align:left;min-width:570px}td,th{border-bottom:1px solid #d9e2de;padding:8px}b{color:#067257}em{font-style:normal;color:#a43b21}tr.win{background:#e0f4e9}summary{cursor:pointer}details details{background:#f5f7fa;font-size:14px}li{margin:.4em 0}pre{white-space:pre-wrap;font:inherit}a{color:#095549}meter{width:94px}</style><header><small>LUMORA BRAIN　 /　 LAB 03　 /　 2026.12.14</small><h1>Hindsight 能否找回那次失败？</h1>90 天 · 540 条模拟记录 · 18 道原题 · 10 道补测题</header>
<h2>01　结论与边界</h2><section>完整组合在同一套题中答对 18 道，相关证据逐题可查。行动复盘能找齐四次尝试，包括唯一的失败。没有后台整合的独立对照库也能通过带行动标签的 Reflect 得到相同结论。<p>建议仅做只读候选。这里测的是询问时能否找到决定，并没有给 Agent 权限修改任务，也没有对真实日期的自主唤醒、通知送达做测试。单套复用题不能估算生产准确率。</p></section>
<h2>02　逐项对照</h2><section><table><tr><th>方案</th><th>核心事实命中</th><th>期限与状态 /9</th><th>行为复盘</th></tr>"""
for t,title in names.items():
 ok=passes[t];n=len(ok)
 s+=f'<tr class="{"win" if n==18 else ""}"><td>{title}</td><td><meter min="0" max="18" value="{n}"></meter> {n}/18</td><td>{len(ok&agenda)}/9</td><td>{"完整" if 17 in ok else "缺失"}</td></tr>'
s+='''</table><p>期限与状态为题 1、2、4–10。主测最多取 40 条候选，重排用本地量化 BGE-reranker-base 对中文问题和候选成对打分，取前 8 条。相同输入复用回答。上轮为存档，三项补测扩大候选范围，不能与主测混为单因素对照。上轮事实全量组也限定在当时已产生的事实。</p><p>逐事件使用 chunks 保存短原文，不调用逐条实体提取。范围过滤依据项目名、摄影、吉他、晨跑及行动关键词。整合组同时开启 prefer_observations，无法拆分整合和优先排序的单独贡献。无整合组仅检索 world 类型。每阶段原始事件与整合结果在同一测试库，前期观察可能已影响后期检索的图结构。</p></section>
<h2>03　四次行动的复盘</h2><section>9 月 10 日、10 月 17 日、11 月 22 日成功，9 月 17 日写完五分钟没能继续。9 月 5 日制定规则不算实践。上述过程用虚构记录模拟。</section>'''
for title,t in [('未整合的独立对照库','before'),('完成后台整合的实验库','reflect')]:
 s+=f'<details><summary>{title} · 展开原生 Reflect</summary><pre>{esc(load(t))}</pre></details>'
s+='''<h2>04　每道原题的回答和依据</h2><p>按第二轮核心事实人工评分，未知计错。第 13 题按当前每周安排评分，“最新练习日”有歧义；第 16 题按发布决定评分。点击问题再展开任一组。绿色仅表示命中评分要点，证据为派生或原始候选，不能自动视为已核实事实。</p>'''
with open('results.csv','w',encoding='utf-8-sig',newline='') as f:
 w=csv.writer(f);w.writerow(['编号','截至','问题','预期',*names.values()])
 for i,(dt,q) in enumerate(rows,1):
  w.writerow([i,dt,q,expected[i-1],*[ans[t][i-1]['answer'] for t in names]])
  s+=f'<details><summary>{i}　{dt}　{q}</summary>预期　{expected[i-1]}'
  for t in ['mergedR']+[k for k in names if k!='mergedR']:
   a=ans[t][i-1];color='b' if i in passes[t] else 'em'
   s+=f'<details><summary><{color}>{names[t]}　{esc(a["answer"])}</{color}></summary>模型引用序号 {a["proof"]}<ol>'+''.join('<li>'+esc(x)+'</li>' for x in hits[t][q])+'</ol></details>'
  s+='</details>'
s+='<h2>05　补测 · 截至 11 月 29 日</h2><p>8 道改写中 7 道完整，1 道部分回答；另 2 道缺失信息题均没有编造。第一题问最早名字，证据是代号，保守区分两者是合理的，但未返回已有代号。未计入原题分数。</p>'
for q,a in zip(load('extrahits'),load('extraanswers')):
 s+='<details><summary>'+esc(q)+'</summary>'+esc(a['answer'])+'<ol>'+''.join('<li>'+esc(x)+'</li>' for x in load('extrahits')[q])+'</ol></details>'
s+='''<h2>06　资源与复现</h2><section>第一套试跑逐条语义去重达到 155 次请求上限，未完成，未用于计分。换空库设置 CONSOLIDATION_DEDUP_THRESHOLD=1.0，关闭额外的逐条模型去重；在 5 个时间点直接执行原生后台任务函数并等待完成，处理 360、36、108、18、18 条。最终数据库行计数为 540 条 world、728 条 observation，含相似内容，非唯一知识数。此处未验证后台调度或长期自动运行。<p>初次试跑约 23.8 万 token；追加 259 次请求，约 90.46 万 token；含探测、整合、回答和对照，非日常费用预测。运行环境 Hindsight API Slim 1.3.2、pg0、DeepSeek Flash、中文 BGE-small-zh-v1.5、RRF、Xenova/bge-reranker-base ONNX 量化。无真实用户原文，无生产写入。</p>原始事件在实验包 events.json。<a href="https://github.com/vectorize-io/hindsight">Hindsight</a>　<a href="https://huggingface.co/Xenova/bge-reranker-base">重排模型</a></section></html>'''
Path('report.html').write_text(s,encoding='utf8')
assert len(rows)==18 and all(len(a)==18 for a in ans.values())
