import sqlite3,json,sys,tempfile
# two successive events per independent stream
stories=[
('自然到期','试用海盐日记一周，再考虑要不要改版','今天试用时觉得字体有点小',[21]),
('决定延长','先体验七天海盐日记再定改不改','海盐日记再晚两天评估，改到23号',[23]),
('取消','从今天开始用海盐日记一周再回顾','决定不再用海盐日记，复盘也取消',[]),
('已复盘','先体验海盐日记一周再评估','提前做完海盐日记复盘了，决定暂时不动',[]),
('误导性完成','先体验海盐日记一周再评估','海盐日记的复盘模板准备好了，还没正式评估',[21]),
('重启','今天决定体验海盐日记一周再评估','海盐日记今天重新开始试用七天再回顾',[24]),
('仅兴趣','有点想体验海盐日记，等有空再说','这周很忙，还没开始',[]),
('周日','这周日回顾拖延实践','这两天没什么进展，还是经常拖延',[20]),
('不同项目','海盐日记试用七天再决定下一步','蓝鲸日记复盘完了，功能暂时够用',[21]),
('模糊反馈','试用海盐日记一周再考虑改进','今天又给海盐日记记了一条体验反馈',[21])]
if len(sys.argv)>1:
 phase=int(sys.argv[1])
 old={} if phase==1 else {i:(a,d) for i,a,k,d in json.load(open('first.json'))[0][1]}
 rows=[]
 for i,(_,x,y,_) in enumerate(stories,1):
  hist={} if phase==1 or old[i][0]!='review' else {1:'12-14 '+x+'（计划回顾日期 '+old[i][1]+'）'}
  rows.append([i,hist,'12-14 '+x if phase==1 else '12-17 '+y])
 print('jobs='+ascii([['phase'+str(phase),rows]]))
else:
 with tempfile.TemporaryDirectory(dir='.') as tmp:
  def connect():return sqlite3.connect(tmp+'/state.db')
  c=connect()
  c.executescript('create table plans(id integer primary key,due text);create table sent(id integer primary key);');c.close()
  for phase in ['first','second']:
   out=json.load(open(phase+'.json'))[0]
   print(phase,out[1],out[2])
   c=connect()
   for i,a,k,d in out[1]:
    if a=='review' and d:c.execute('insert or replace into plans values(?,?)',(i,d))
    if k==1 and a=='move' and d:c.execute('update plans set due=? where id=?',(d,i))
    if k==1 and a in ('cancel','done'):c.execute('delete from plans where id=?',(i,))
   c.commit();c.close()
  got={i:[] for i in range(1,11)}
  for day in range(17,26):
   for _ in range(2):
    c=connect()
    for i, in c.execute("insert or ignore into sent select id from plans where due<=? returning id",('12-'+str(day),)):got[i].append(day)
    c.commit();c.close()
  print([(name,exp,got[i]) for i,(name,_,_,exp) in enumerate(stories,1)])
  print('pass',sum(got[i]==e for i,(_,_,_,e) in enumerate(stories,1)))
