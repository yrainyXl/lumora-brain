import sqlite3,tempfile,json
from cases import *
# independently replay model-generated decisions, reopen DB for every check
with tempfile.TemporaryDirectory(dir='.') as tmp:
 path=tmp+'/events.db'
 rows={r[0]:r[1:] for mode,b,_,_ in json.load(open('recent.out')) if mode=='full' for r in b}
 def db():return sqlite3.connect(path)
 c=db();c.executescript('create table plans(id integer primary key,due text,state text);create table sent(id integer primary key);');c.close()
 def apply(n):
  a,i,d=rows[n]
  c=db()
  if a=='review': c.execute("insert or ignore into plans values(1,?,'open')",(d,))
  if a=='move': c.execute("update plans set due=? where id=?",(d,i))
  if a=='cancel': c.execute("update plans set state='cancel' where id=?",(i,))
  c.commit();c.close()
 def check(day):
  c=db()
  k=c.execute("insert or ignore into sent select id from plans where state='open' and due<=?",(day,)).rowcount
  c.commit();c.close();return k
 def seed():
  c=db();c.executescript("delete from sent;delete from plans;insert into plans values(1,'12-14','open')");c.commit();c.close()
 apply(1);apply(1)
 print('implicit, duplicate, reopen',check('12-20'),check('12-21'),check('12-21'))
 seed();apply(11);print('moved',check('12-14'),check('12-16'))
 seed();apply(16);print('cancelled',check('12-14'))
 seed();print('missed day',check('12-15'),check('12-16'))
