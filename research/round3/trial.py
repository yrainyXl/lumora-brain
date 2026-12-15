from cases import *
from datetime import datetime
import asyncio,sys,re
base,key=endpoint()
home=Path('.labhome').resolve()
os.environ.update(HF_HUB_OFFLINE='1',LITELLM_LOCAL_MODEL_COST_MAP='True',DO_NOT_TRACK='1')
for k,v in dict(DATABASE_URL='pg0://lumora-research-3',LLM_PROVIDER='deepseek',LLM_API_KEY=key,LLM_MODEL=os.getenv('LAB_MODEL','deepseek-flash'),LLM_BASE_URL=base,EMBEDDINGS_PROVIDER='openai',EMBEDDINGS_OPENAI_BASE_URL=os.getenv('LAB_EMBED_URL',base),EMBEDDINGS_OPENAI_API_KEY=(os.environ['LAB_EMBED_KEY'] if 'LAB_EMBED_URL' in os.environ else key),EMBEDDINGS_OPENAI_MODEL=os.getenv('LAB_EMBED_MODEL','bge'),EMBEDDINGS_OPENAI_DIMENSIONS='512',RERANKER_PROVIDER='rrf',RETAIN_EXTRACTION_MODE='chunks',ENABLE_OBSERVATIONS='true',ENABLE_AUTO_CONSOLIDATION='false',CONSOLIDATION_DEDUP_THRESHOLD='1.0',CONSOLIDATION_LLM_BATCH_SIZE='12',CONSOLIDATION_MAX_MEMORIES_PER_ROUND='0',LOG_LEVEL='warning').items():os.environ['HINDSIGHT_API_'+k]=v
from hindsight_api.engine.memory_engine import MemoryEngine
from hindsight_api.models import RequestContext
from hindsight_api.engine.consolidation import run_consolidation_job
ctx=RequestContext(internal=True)
bank='fresh3'
def tags(x):
 a=[k for k in ['灰杉笔记','蓝杉笔记','摄影','晨跑','吉他'] if k in x]
 if re.search('铅笔法|粗稿|怕|担心|拖延|动笔',x):a+=['行动']
 return a or ['其他']
def dt(i):return datetime.fromisoformat(day(i)+'T18:00:00+08:00')
def load(name,default):
 p=Path(name+'.json')
 return json.loads(p.read_text(encoding='utf8')) if p.exists() else default
async def snapshot(m,b,which):
 data=load(which,{})
 for q in queries[b]:
  res=await m.recall_async(bank_id=bank,query=q,request_context=ctx,max_tokens=7200,question_date=dt(b*3+2),fact_type=None if which=='merged' else ['world'],tags=None if which=='event' else tags(q),prefer_observations=(which=='merged'))
  data[q]=[x.text for x in res.results[:40]]
  print(which,b,len(data[q]))
 dump(which+'.json',data)
async def main():
 m=MemoryEngine()
 await m.initialize()
 print('initialized')
 try:
  for b in range(int(sys.argv[1]),int(sys.argv[2])):
   if 'skip' not in sys.argv:
    inp=[dict(content=day(i)+' '+x,document_id=f'e{i:02}-{j}',event_date=dt(i),tags=tags(x)) for i in range(3*b,3*b+3) for j,x in enumerate(records(i))]
    ids=await m.retain_batch_async(bank_id=bank,contents=inp,request_context=ctx)
    print('retained',b,len(ids))
   if b in queries:
    await snapshot(m,b,'event')
    await snapshot(m,b,'scoped')
    if 'merge' in sys.argv:
     result=await run_consolidation_job(memory_engine=m,bank_id=bank,request_context=ctx,caller_requested=True)
     print('merged',b,str(result)[:500])
     await snapshot(m,b,'merged')
    async with m._pool.acquire() as c:
     rows=await c.fetch("select document_id,text,tags,fact_type from memory_units where bank_id=$1",bank)
     print('units',len(rows))
     dump('state'+str(b)+'.json',[dict(x) for x in rows])
  if 'reflect' in sys.argv:
   r=await m.reflect_async(bank_id=bank,query='用中文复盘九至十一月铅笔法的触发条件与每次实际尝试，列出成功失败的具体日期与证据，不要将行动规则算成尝试。',request_context=ctx,tags=['行动'])
   dump('reflect.json',r.text)
 finally:await m.close()
if __name__=='__main__':asyncio.run(main())
