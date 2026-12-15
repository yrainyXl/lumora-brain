from rank import *
import re
wide={};dual={};fact={}
facts=json.loads(Path('../round2/hifacts.json').read_text(encoding='utf8'))
for b,qs in queries.items():
 p=Path('state'+str(b)+'.json')
 if not p.exists():continue
 rows=read('state'+str(b))
 for q in qs:
  target=next(k for k in ['灰杉笔记','蓝杉笔记','摄影','晨跑','吉他','行动'] if k in q or k=='行动')
  xs=[r['text'] for r in rows if target in r['tags'] and r['fact_type']=='world']
  ys=[r['text'] for r in rows if target in r['tags'] and r['fact_type']=='observation']
  wide[q]=sorted(xs)
  dual[q]=sorted(set(xs+ys))
  fact[q]=[x['text'] for x in facts if int(x['document_id'].split('-')[1])<=b]
  print(b,target,len(xs),len(ys))
run('wide',wide)
run('dual',dual)
run('fact',fact)
