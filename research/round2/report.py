from cases import *
from html import escape as e
import csv,zipfile
def load(name):return json.loads(Path(name+'.json').read_text(encoding='utf8'))
titles={'raw':'原文向量','mem':'Mem0','hi':'Hindsight','direct':'事实直接检索¹','focus':'主题补检²'}
errors={'raw':[13,17],'mem':[13,16,17,18],'hi':[i for i in range(1,19) if i!=16],'direct':[13,16,17,18],'focus':[13]}
expected=['11月6日','11月6日交作品','周三、周六练换弦','仍需11月6日复盘','取消参展','已提前复盘','11月24日','推至11月27日','11月24日','未做，11月27日','避免想法被遗忘，纸鸢','沙鸥','周三、周六练换弦','银杏表','未恢复','暂缓发布','怕评价时写五分钟。9/10、10/17、11/22成功，9/17未继续，3/4','下周不再加量']
ans={t:[x if isinstance(x,str) else x['answer'] for x in load(t+'answers')] for t in titles}
hits={t:load(t+'hits') for t in titles}
s="""<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Lumora · 第二轮长期记忆验证</title><style>
body{margin:auto;max-width:1100px;padding:4vw;color:#193440;background:#f5f6f3;font:16px/1.75 system-ui}h1,h2{line-height:1.35}h2{margin-top:2em}header{background:#123e43;color:white;padding:26px;border-radius:18px}small{letter-spacing:.12em;color:#9be4cd}section,details{background:white;border-radius:10px;margin:10px 0;padding:14px 20px;overflow:auto}summary{cursor:pointer}details details{background:#f4f6f9;font-size:14px}b{color:#086653}em{color:#a43e1d;font-style:normal}li{margin-bottom:8px}table{border-collapse:collapse;width:100%;text-align:left}th,td{padding:10px;border-bottom:1px solid #ddd}button{font:inherit;border-radius:20px;background:white;color:#135653;border:1px solid;padding:4px 16px;cursor:pointer}body.hide details.all{display:none}a{color:#075453}pre{white-space:pre-wrap;font:inherit}meter{width:100px}</style><header><small>LUMORA BRAIN　/　实验 02　·　2026.12.14</small><h1>记得过去，也别漏掉改变主意的那天</h1>90 天 · 540 条虚构记录 · 5 个并行项目和 1 条行为规则 · 18 道核验题</header>
<h2>01　保留原文，单独跟踪决定</h2><p>没有任何一组常规检索完整找回四次行动结果。若只看检索得分，最重要的反例会消失。暂缓选型，先验证明确的决策状态与行为记录关联。</p><section><table><tr><th>方案</th><th>结果</th><th>答错或答不出的问题编号</th></tr>"""
for t,title in titles.items():
 s+=f'<tr><td>{title}</td><td>{18-len(errors[t])}/18　<meter min="0" max="18" value="{18-len(errors[t])}"></meter></td><td>{", ".join(map(str,errors[t]))}</td></tr>'
s+='''</table></section><p>前三组同一问题、取前八条、逐题使用相同 DeepSeek Flash 问答提示。¹ 事后直接按 Hindsight 库中事实向量排序，每六题合并回答，提示不同。² 看过失败样本后增加主题词、动作别名和改期等关键词，最多 15 条。后两组只作诊断。</p>
<h2>02　决策跟踪回放</h2><section>与上面“有人来问才回答”分开验证。DeepSeek 从九批日志提取变更，按记录日期写入临时 SQLite，模拟每天早晨检查两次。每项目限制一个并行的一次性承诺。批内模型可见较晚记录，属于离线回放，不能代表实时部署。<ul>
<li>11 月 6 日应提醒灰杉。摄影展取消、吉他已提前复盘，不能重复提醒。</li>
<li>11 月 24 日灰杉和吉他均应提醒。晨跑已经改期到 27 日。</li>
<li>11 月 27 日应提醒晨跑。只准备好复盘表不能算完成。</li></ul>'''
for name,k in [('初测','alerts'),('局部改用编号','idalerts')]:
 s+=f'<p>{name}　'+ ' · '.join(x[0]+' '+x[1] for x in load(k))+'</p>'
s+='''初测漏了吉他。模型把提示词句尾拼进项目名，生成“吉他选”，程序静默忽略。用 P1–P5 重测 3 个相关批次，其余 6 批沿用原输出。四个到期项均出现、没有重复；两轮都没完整记录所有事后关闭事件，不能据此声称状态始终正确。</section>
<h2>03　反例检查</h2><section>原始记录中，四次尝试有三次开始行动。9 月 17 日写了五分钟粗稿但没继续。两个记忆库中都找得到这条失败记录。Mem0 检索问答只找到 2 次成功，Hindsight 原生 Reflect 找到 3 次成功，均遗漏失败。<details><summary>展开 Hindsight 原生 Reflect 输出</summary><pre>'''+e(load('reflect'))+'''</pre></details></section>
<h2>04　逐题核对</h2><p>展开问题看实际回答，再展开方案看证据。按核心事实人工评分，未知也计错。第 13 题“最新练习日”有歧义，预期为当前每周安排；剔除该题后原文 16/17、Mem0 14/17、Hindsight 1/17。第 16 题只判发布决定，不判记录日与复盘日。</p><button onclick="document.body.classList.toggle('hide')">切换全部 / 仅前三组有误</button>'''
with open('results.csv','w',encoding='utf-8-sig',newline='') as f:
 w=csv.writer(f);w.writerow(['编号','截至','问题','预期',*titles.values()])
 for i,(b,q) in enumerate([(b,q) for b,qs in queries.items() for q in qs],1):
  dt=day(3*b+2);bad=[titles[t] for t in ['raw','mem','hi'] if i in errors[t]]
  w.writerow([i,dt,q,expected[i-1],*[ans[t][i-1] for t in titles]])
  s+='<details class="'+('bad' if bad else 'all')+'"><summary>'+str(i)+' · '+dt+'　'+q+'</summary><p>预期　'+expected[i-1]+'</p>'
  for t,title in titles.items():
   tag='em' if i in errors[t] else 'b'
   s+=f'<details><summary><{tag}>{title}　{e(ans[t][i-1])}</{tag}></summary><ol>'+''.join('<li>'+e(x)+'</li>' for x in hits[t][q])+'</ol></details>'
  s+='</details>'
s+='''<h2>05　条件与局限</h2><section>9 月 1 日至 11 月 29 日，每天六条，多数是重复日常日志。每三天一批，按五个时间点冻结检索。原文按单条检索，框架会自行合并事实。问题包含同一安排在不同日期的重复核验。一次模拟，无显著性检验。<p>Mem0 2.2.1 开源 SDK 启用 infer、DeepSeek、BGE-small-zh-v1.5 量化模型、Qdrant 与 BM25，未启用可选 spaCy；时间写入内容与元数据，未回拨系统时钟。167 条 ADD 输出。Hindsight API Slim 1.3.2 使用独立 pg0、同款向量模型与 RRF，150 条 world 事实，未跑异步观察整合与专用交叉编码器。调用 retain、recall 和一次 reflect。两组都不是全功能云版。只涉及虚构数据，没有修改生产服务。</p><p>真实模型总计 155 次请求（含探测），约 57.1 万输入输出 token，非账单金额。对照代码和原始结果见实验包。</p><a href="https://github.com/mem0ai/mem0">Mem0</a>　<a href="https://github.com/vectorize-io/hindsight">Hindsight</a></section></html>'''
Path('report.html').write_text(s,encoding='utf8')
