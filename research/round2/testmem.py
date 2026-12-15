from cases import *
import tempfile
root=tempfile.mkdtemp(dir='.')
os.environ.update(MEM0_TELEMETRY='false',MEM0_DIR=root,HF_HUB_OFFLINE='1')
from mem0 import Memory
from fastembed import SparseTextEmbedding
base,key=endpoint()
m=Memory.from_config(dict(history_db_path=root+'/h.db',vector_store=dict(provider='qdrant',config=dict(path=root+'/db',embedding_model_dims=512,collection_name='round2')),llm=dict(provider='openai',config=dict(model=os.getenv('LAB_MODEL','deepseek-flash'),openai_base_url=base,api_key=key)),embedder=dict(provider='openai',config=dict(model=os.getenv('LAB_EMBED_MODEL','bge'),openai_base_url=os.getenv('LAB_EMBED_URL',base),api_key=(os.environ['LAB_EMBED_KEY'] if 'LAB_EMBED_URL' in os.environ else key),embedding_dims=512))))
m.vector_store._bm25_encoder=SparseTextEmbedding(model_name='Qdrant/bm25',specific_model_path=str(Path('bm').resolve()))
results={};stored=[]
for b in range(30):
 end=day(b*3+2)
 r=m.add(batch(b),user_id='sim',metadata={'batch':b,'end':end},infer=True)
 print(b,len(r['results']),flush=True)
 stored.append(r);dump('memstore.json',stored)
 if b in queries:
  for q in queries[b]:
   res=m.search(q,filters={'user_id':'sim'},top_k=8)['results']
   results[q]=[x['memory'] for x in res]
   dump('memhits.json',results)
m.vector_store.client.close()
