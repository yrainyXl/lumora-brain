from cases import *
import sys,concurrent.futures
def ask(pair):
 n,(b,q,h)=pair
 p='''你在评测个人记录。今日为'''+day(b*3+2)+'''。根据提供的候选记忆回答问题，注意事件发生日、改期与不同项目，明确以最后有效决定为准。只引用能支持答案的证据，不能猜。输出JSON对象{"answer":"简短中文答案，日期用MM-DD","proof":[从1开始的候选索引]}。无证据写未知。若问方法请列出所有尝试的日期、是否起效，成功数与总数，区分规则和实际行动，不推测因果。'''
 obj=post('/chat/completions',dict(messages=[dict(role='system',content=p),dict(role='user',content=q+'\n'+json.dumps(dict(enumerate(h,1)),ensure_ascii=False))],response_format={'type':'json_object'}))
 return json.loads(obj['choices'][0]['message']['content'])
if __name__=='__main__':
 tag=sys.argv[1];hits=json.loads(Path(tag+'hits.json').read_text(encoding='utf8'))
 rows=[(b,q,hits[q]) for b,qs in queries.items() for q in qs if q in hits]
 with concurrent.futures.ThreadPoolExecutor(3) as pool:
  ans=list(pool.map(ask,enumerate(rows)))
 dump(tag+'answers.json',ans)
 for n,x in enumerate(ans):print(n+1,x['answer'])
