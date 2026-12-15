from cases import *
import sqlite3,tempfile
# Extract single-date commitments; ask for deltas, never show subsequent events.
bounds=[-1,29,49,57,65,69,76,83,86,89]
topics=['灰杉笔记','蓝杉笔记','摄影展','晨跑','吉他']
prompt="""给出已知单次承诺及下一批个人日志。逐日识别约定，包括试用N天再决定（从原日加N天）、应当复盘、交付。只管有明确日期或可推算日期的单次约定。忽略习惯、重复计划、普通日志。改期替代旧日期，取消与已完成的约定不再提醒，准备提纲不算完成。同名项目可重启，一个项目本实验只有一个并行的单次约定。不同项目分开。返回JSON {"events":[["MM-DD","项目名","set或close","到期MM-DD或空字符串","原文依据"]]}。第一列是依据记录日期，项目名字段必须返回项目编号，枚举为 P1=灰杉笔记、P2=蓝杉笔记、P3=摄影展、P4=晨跑、P5=吉他。无相关变化时空数组。"""
with tempfile.TemporaryDirectory(dir='.') as tmp:
 def connect():return sqlite3.connect(tmp+'/tracks.sqlite')
 c=connect();c.executescript("create table agenda(project text primary key,due text);create table sent(project text,due text,unique(project,due));");c.close()
 logs=[];alerts=[]
 for l,r in zip(bounds,bounds[1:]):
  c=connect();before=dict(c.execute('select * from agenda'));c.close()
  text='\n'.join(day(i)+' '+' '.join(records(i)) for i in range(l+1,r+1))
  p=dict(messages=[dict(role='system',content=prompt),dict(role='user',content=str(before)+'\n'+text)],response_format={'type':'json_object'})
  result=post('/chat/completions',p) if r in [65,83,86] else None
  events=json.loads(result['choices'][0]['message']['content'])['events'] if result else json.loads(Path('changes.json').read_text(encoding='utf8'))[len(logs)]
  logs.append(events);dump('idchanges.json',logs)
  for i in range(l+1,r+1):
   now=day(i)[5:]
   for _ in range(2):
    c=connect()
    for proj,due in c.execute('insert or ignore into sent select project,due from agenda where due<=? returning *',(now,)):alerts.append([now,proj,due])
    c.commit();c.close()
   c=connect()
   for when,proj,op,due,evidence in events:
    if proj in ('P1','P2','P3','P4','P5'):proj=topics[int(proj[1])-1]
    if when!=now or proj not in topics:continue
    if op=='set':c.execute('insert or replace into agenda values(?,?)',(proj,due))
    elif op=='close':c.execute('delete from agenda where project=?',(proj,))
   c.commit();c.close()
 dump('idalerts.json',alerts);print(alerts)
