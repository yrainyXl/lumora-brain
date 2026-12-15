from score import *
from replay import stories,got
from html import escape
cols=['recent','full','linked','mem','hard','hardfull']
heads=['最近三条','全部短历史','已知相关记录','Mem0 前三','强干扰向量前三','强干扰全部']
zh=dict(review='建立复盘',cancel='取消',move='改期',done='完成',none='不行动',cue='触发规则',due='已到期',clarify='需澄清')
def fmt(r):
 a,i,d=r
 return zh[a]+(' #'+str(i) if i else '')+' '+d
def tr(vals):return '<tr>'+''.join('<td>'+str(v)+'</td>' for v in vals)+'</tr>'
s="""<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Lumora Brain · 记忆与决策实验</title><style>body{font:16px/1.7 system-ui;color:#162f39;background:#f5f7f6;max-width:1180px;margin:auto;padding:4vw}h1,h2{line-height:1.3}h2{margin-top:2em}small{letter-spacing:.1em;color:#13695c}section{overflow:auto;background:white;border-radius:14px}table{width:100%;border-collapse:collapse;font-size:14px}td{border-bottom:1px solid #e3e9e8;padding:10px}tr:first-child{font-weight:bold;background:#193f47;color:white}b{color:#06735f}em{font-style:normal;color:#a03919}summary{cursor:pointer;min-width:105px}details[open]{min-width:270px}button{padding:8px 16px;border:1px solid #137766;border-radius:18px;color:#137766;background:white;cursor:pointer}body.hide tr.good{display:none}</style><small>LUMORA BRAIN　/　2026.12.14　/　隔离实验 01</small><h1>记得决定，也要在对的日期提醒</h1><p>先保留原始记录，把有效决定和期限独立保存。一次真实 DeepSeek Flash 调用实验，输入均为虚构中文场景。未访问生产数据库，未接入 App。</p>
<h2>01　连续决策回放 · 10 / 10</h2><p>12 月 14 日写入决定，17 日交给模型判断新反馈。17–25 日每天两次重开 SQLite 检查。日期为 12 月的日号，空白用 — 表示。每例仅一个有效事项。</p><section><table>"""
s+=tr(['场景','第一条记录','后续反馈','期望','实际'])
for i,(title,x,y,exp) in enumerate(stories,1):s+=tr([title,x,y,exp or '—',got[i] or '—'])
s+='</table></section><h2>02　上下文对照 · 20 例</h2><p>点击场景查看输入。严格要求动作、来源编号和日期全部正确。绿色为一致，橙色显示实际错误。强干扰组额外加入 8 条相似记录，其余组有 4 条无关记录，已知相关组由人工提供正确的历史范围。</p><button onclick="document.body.classList.toggle(\'hide\')">切换全部 / 含错误案例</button><p></p><section><table>'
s+=tr(['场景','预期']+[title+' '+str(sum(data[m][i]==list(t[3:]) for i,t in enumerate(items,1)))+'/20' for m,title in zip(cols,heads)])
for i,(title,h,q,*expected) in enumerate(items,1):
 s+=tr(['<details><summary>'+title+'</summary>'+escape(q)+'<br>'+'<br>'.join('#'+str(j)+' '+x for j,x in enumerate(h,1))+'</details>',fmt(expected)]+['<b>✓</b>' if data[m][i]==expected else '<em>'+fmt(data[m][i])+'</em>' for m in cols]).replace('<tr>','<tr class="good">' if all(data[m][i]==expected for m in cols) else '<tr>')
s+='''</table></section><h2>03　触发与边界</h2><p>AgentOS 单模块测试中，单次到期、错过补发、移除取消、移除后重建改期表现符合预期。全新实例没有继承提醒，重复注册触发两次。默认 0.7 阈值下，一条同义表达得分 0.663 未触发，反义句得分 0.799 反而触发。</p><p>Mem0 2.2.1 使用 infer=False、Qdrant 本地库与 BGE-small-zh-v1.5 量化版。未启用 spaCy 和 BM25，原文写入，日期保存在元数据中。基础组的前三顺序与单独 BGE 完全一致。强干扰组仅运行 BGE。样本少、每批十例、单轮、无盲测，不能据此估算生产准确率。未实测 Hindsight。最近三条为人为缩减的消融组，并非生产评测。</p><p>来源　<a href="https://github.com/mem0ai/mem0">Mem0</a> · <a href="https://github.com/framerslab/agentos/blob/master/src/cognition/memory/retrieval/prospective/ProspectiveMemoryManager.ts">AgentOS 实测模块</a> · <a href="https://huggingface.co/Xenova/bge-small-zh-v1.5">BGE</a></p></html>'''
open('report.html','w',encoding='utf8').write(s)
