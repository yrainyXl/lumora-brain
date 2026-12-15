from cases import *
hits=json.loads(Path('directhits.json').read_text(encoding='utf8'))
rows=[(day(b*3+2),q,hits[q]) for b,qs in queries.items() for q in qs]
results=[]
for i in range(0,len(rows),6):
 prompt='每题独立，输入[截至日期,问题,候选记忆]。根据该题证据回答，区分不同项目、改期、已完成，按最后有效决定回答，未知不猜。若问方法列每次实际尝试日期和成败，不能把规则算作尝试。输出JSON对象{"answers":["简短答案",...]}，按顺序6条。'
 p=dict(messages=[dict(role='system',content=prompt),dict(role='user',content=json.dumps(rows[i:i+6],ensure_ascii=False))],response_format={'type':'json_object'})
 res=post('/chat/completions',p)
 results+=json.loads(res['choices'][0]['message']['content'])['answers']
 dump('directanswers.json',results)
for i,r in enumerate(results):print(i+1,r)
