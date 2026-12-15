from cases import *
import numpy as np,onnxruntime as ort
from tokenizers import Tokenizer
from collections import OrderedDict
def read(tag):return json.loads(Path(tag+'.json').read_text(encoding='utf8'))
token=Tokenizer.from_file('tokenizer.json')
token.enable_truncation(max_length=288)
token.enable_padding(pad_id=1,pad_token='<pad>')
opt=ort.SessionOptions();opt.intra_op_num_threads=4
session=ort.InferenceSession('model.onnx',sess_options=opt,providers=['CPUExecutionProvider'])
cache=read('rankcache') if Path('rankcache.json').exists() else {}
def score(q,xs):
 scores=cache.setdefault(q,{})
 todo=[x for x in xs if x not in scores]
 for k in range(0,len(todo),12):
  group=todo[k:k+12]
  ts=token.encode_batch([(q,x) for x in group])
  inputs={'input_ids':np.asarray([x.ids for x in ts],dtype=np.int64),'attention_mask':np.asarray([x.attention_mask for x in ts],dtype=np.int64)}
  pred=session.run(None,inputs)[0].reshape(-1).tolist()
  assert len(group)==len(pred)
  scores.update(zip(group,pred))
 return sorted(xs,key=scores.get,reverse=True)
def run(tag,d):
 ranked={}
 for q,xs in d.items():
  ranked[q]=score(q,xs)[:8]
 dump('rankcache.json',cache)
 dump(tag+'hits.json',{q:xs[:8] for q,xs in d.items()})
 dump(tag+'Rhits.json',ranked)
 print(tag,len(d),sum(map(len,cache.values())))
if __name__=='__main__':
 for tag in ['event','scoped','merged']:
  if Path(tag+'.json').exists():run(tag,read(tag))
