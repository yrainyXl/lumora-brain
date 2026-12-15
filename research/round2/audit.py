from cases import *
import numpy as np,re
facts=json.loads(Path('units.json').read_text(encoding='utf8'))
vec=np.array([json.loads(x.pop('vec')) for x in facts]);dump('hifacts.json',facts)
out={}
for b,qs in queries.items():
 ids=[i for i,x in enumerate(facts) if int(x['document_id'].split('-')[-1])<=b]
 for q in qs:
  v=post('/embeddings',{'input':q})['data'][0]['embedding']
  scores=vec[ids]@np.array(v)/np.linalg.norm(vec[ids],axis=1)
  out[q]=[facts[ids[i]]['text'] for i in np.argsort(-scores)[:8]]
dump('directhits.json',out)
