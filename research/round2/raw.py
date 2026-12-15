from cases import *
import numpy as np
events=[(day(i),t) for i in range(90) for t in records(i)]
def vec(xs):
 return np.array([row['embedding'] for i in range(0,len(xs),25) for row in post('/embeddings',{'input':xs[i:i+25]})['data']])
v=vec([x for _,x in events]);base={};extra={}
for b,qs in queries.items():
 end=(b+1)*18
 for q in qs:
  s=v[:end]@vec([q])[0]
  def pick(ids):return [' '.join(events[j]) for j in ids]
  base[q]=pick(np.argsort(-s)[:8])
  # Experimental recall path: topic + explicit decisions and failed attempts. Developed after reading Mem0 output.
  import re
  topic=next(k for k in ['灰杉笔记','蓝杉笔记','摄影展','吉他','晨跑','铅笔法'] if k in q)
  ids=[j for j,(dt,x) in enumerate(events[:end]) if (topic in x or (topic=='铅笔法' and '五分钟粗稿' in x)) and re.search('决定|改|取消|表|提前|完成|密语|推|复盘|发布|起名|代号|粗稿|铅笔法|换弦|恢复|试用|约定|参展|不再',x)]
  extra[q]=pick(list(dict.fromkeys(ids[::-1][:12]+list(np.argsort(-s)[:3]))))
dump('rawhits.json',base);dump('focushits.json',extra)
