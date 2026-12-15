import sys,json
from cases import *
jobs=[]
for mode in sys.argv[1:]:
 rows=[]
 for n,(title,h,q,*_) in enumerate(items,1):
  if mode.startswith("hard"): import stress
  d=history(h)
  if mode=='recent': ids=list(d)[-3:]
  elif mode=='full':ids=list(d)
  elif mode=='linked': ids=list(d)[:len(h)] # ideal project membership upper bound
  else: ids=json.load(open(mode+'.json'))[n-1]
  rows.append([n,{str(i):d[i] for i in sorted(ids)},q])
 for k in (0,10):jobs.append([mode,rows[k:k+10]])
print('jobs='+ascii(jobs))
