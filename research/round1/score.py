from cases import *
import json,glob,csv
data={}
total=0
for file in sorted(glob.glob('*.out')):
 for batch in json.load(open(file,encoding='utf-8-sig')):
  if len(batch)!=4:print('error',batch);continue
  name,rows,cost,model=batch
  total+=cost
  for n,a,i,d in rows:data.setdefault(name,{})[n]=[a,i,d]
print('tokens',total,model)
table=[['案例','当前输入','预期']+list(data)]
for n,(name,h,q,a,i,d) in enumerate(items,1):
 table.append([name,q,str([a,i,d])]+[str(rows.get(n)) for rows in data.values()])
with open('results.csv','w',encoding='utf-8-sig',newline='') as f:csv.writer(f).writerows(table)
for name,rows in data.items():
 err=[(n,rows.get(n)) for n,(_,_,_,a,i,d) in enumerate(items,1) if rows.get(n)!=[a,i,d]]
 print(name,len(rows),len(items)-len(err),err)
