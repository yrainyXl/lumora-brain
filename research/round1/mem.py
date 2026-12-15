from vectors import *
import os,tempfile
from unittest.mock import patch
os.environ.update(MEM0_TELEMETRY='false',MEM0_DIR=tempfile.mkdtemp(dir='.'))
from mem0 import Memory
class Encoder:
 def embed(self,text,memory_action=None,**kw):return emb(text,memory_action=='search').tolist()
 def embed_batch(self,texts,memory_action=None,**kw):return [self.embed(x,memory_action) for x in texts]
root=os.environ['MEM0_DIR']
with patch('mem0.memory.main.EmbedderFactory.create',return_value=Encoder()),patch('mem0.memory.main.LlmFactory.create',return_value=None):
 m=Memory.from_config(dict(history_db_path=root+'/h.db',vector_store=dict(provider='qdrant',config=dict(path=root+'/db',embedding_model_dims=len(emb('测')),collection_name='synthetic'))))
selected=[]
for n,(name,h,q,*_) in enumerate(items,1):
 u='case'+str(n)
 d=history(h)
 for i,text in d.items():
  m.add(text[6:],user_id=u,metadata={'rid':i,'day':text[:5]},infer=False)
 r=m.search(q[6:],filters={'user_id':u},top_k=3,rerank=False)
 selected.append([x['metadata']['rid'] for x in r['results']])
print(selected)
json.dump(selected,open('mem.json','w'))
