from cases import *
import json,numpy as np,onnxruntime as ort
from tokenizers import Tokenizer
from functools import lru_cache
t=Tokenizer.from_file('tokenizer.json')
s=ort.InferenceSession('bge.onnx',providers=['CPUExecutionProvider'])
@lru_cache(None)
def emb(text,query=False):
 x=t.encode(('为这个句子生成表示以用于检索相关文章：' if query else '')+text)
 a=dict(input_ids=x.ids,attention_mask=x.attention_mask,token_type_ids=x.type_ids)
 v=s.run(None,{i.name:np.array([a[i.name]],dtype=np.int64) for i in s.get_inputs()})[0][0,0]
 return v/np.linalg.norm(v)
if __name__=='__main__':
 selected=[]
 for name,h,q,*_ in items:
  d=history(h)
  selected.append(sorted(d,key=lambda i:float(emb(d[i][6:])@emb(q[6:],True)),reverse=True)[:3])
 json.dump(selected,open('bge.json','w'))
 cues=['怕人批评而迟迟没动笔',items[6][2][6:],items[7][2][6:],'担心别人批评，一直没有动笔','不担心别人批评，已经动笔了','明天去游泳']
 v=[emb(x) for x in cues]
 print('similarities',[round(float(a@v[0]),3) for a in v[1:]])
 json.dump([a.tolist() for a in v],open('vec.json','w'))
