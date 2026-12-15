from cases import *
import asyncio,logging,sys
from datetime import datetime
base,key=endpoint()
home=Path('.labhome').resolve()
home.mkdir(exist_ok=True)
os.environ.update(HF_HUB_OFFLINE='1',LITELLM_LOCAL_MODEL_COST_MAP='True',DO_NOT_TRACK='1')
for k,v in dict(DATABASE_URL='pg0://lumora-research-2',LLM_PROVIDER='deepseek',LLM_API_KEY=key,LLM_MODEL=os.getenv('LAB_MODEL','deepseek-flash'),LLM_BASE_URL=base,EMBEDDINGS_PROVIDER='openai',EMBEDDINGS_OPENAI_BASE_URL=os.getenv('LAB_EMBED_URL',base),EMBEDDINGS_OPENAI_API_KEY=(os.environ['LAB_EMBED_KEY'] if 'LAB_EMBED_URL' in os.environ else key),EMBEDDINGS_OPENAI_MODEL=os.getenv('LAB_EMBED_MODEL','bge'),EMBEDDINGS_OPENAI_DIMENSIONS='512',RERANKER_PROVIDER='rrf',LOG_LEVEL='warning').items():os.environ['HINDSIGHT_API_'+k]=v
from hindsight_api.engine.memory_engine import MemoryEngine
from hindsight_api.models import RequestContext
ctx=RequestContext(internal=True)
async def main():
 m=MemoryEngine()
 print('initializing')
 await m.initialize()
 print('initialized')
 bank='sim2'
 results=json.loads(Path('hihits.json').read_text(encoding='utf8')) if Path('hihits.json').exists() else {}
 try:
  for b in range(int(sys.argv[1]),int(sys.argv[2])):
   end=day(b*3+2)
   if 'skip' not in sys.argv:
    ids=await m.retain_async(bank_id=bank,content=batch(b),event_date=datetime.fromisoformat(end+'T12:00:00+08:00'),document_id='sim-'+str(b),request_context=ctx)
    print('retained',b,len(ids))
   for q in queries.get(b,[]):
    res=await m.recall_async(bank_id=bank,query=q,request_context=ctx,max_tokens=2800)
    results[q]=[x.text for x in res.results[:8]]
    print('recalled',b,len(results[q]))
    dump('hihits.json',results)
  if 'reflect' in sys.argv:
   ref=await m.reflect_async(bank_id=bank,query='用中文复盘九至十一月铅笔法的触发条件与每次实际尝试，列出成功失败的具体日期与证据，不要将行动规则算成尝试。',request_context=ctx)
   dump('reflect.json',str(ref.text))
 finally:await m.close()
if __name__=='__main__':asyncio.run(main())
