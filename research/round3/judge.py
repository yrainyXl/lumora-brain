from evaluate import *
def read(name):return json.loads(Path(name+'.json').read_text(encoding='utf8'))
import hashlib
def job(item):
 key,args=item
 return key,ask((0,args))
cache=read('judgecache') if Path('judgecache.json').exists() else {}
tasks={};lookup={}
for tag in sys.argv[1:]:
 hits=read(tag+'hits')
 keys=[]
 for b,qs in queries.items():
  for q in qs:
   if q not in hits:continue
   inp=(b,q,hits[q])
   key=hashlib.sha256(json.dumps(inp).encode()).hexdigest()
   if key not in cache:tasks[key]=inp
   keys.append(key)
 lookup[tag]=keys
print('distinct requests',len(tasks))
with concurrent.futures.ThreadPoolExecutor(3) as pool:
 for key,ans in pool.map(job,tasks.items()):
  cache[key]=ans
  dump('judgecache.json',cache)
for tag,keys in lookup.items():
 dump(tag+'answers.json',[cache[k] for k in keys])
 print(tag,len(keys))
