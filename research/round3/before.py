import trial as t
from trial import *
async def run():
 m=MemoryEngine()
 await m.initialize()
 try:
  for n in range(0,90,5):
   inp=[dict(content=day(i)+' '+x,document_id=f'e{i:02}-{j}',event_date=dt(i),tags=tags(x)) for i in range(n,n+5) for j,x in enumerate(records(i))]
   await m.retain_batch_async(bank_id='control3',contents=inp,request_context=ctx)
  async with m._pool.acquire() as c:
   print([dict(r) for r in await c.fetch("select fact_type,count(*) as n from memory_units where bank_id='control3' group by fact_type")])
  r=await m.reflect_async(bank_id='control3',query='用中文复盘九至十一月铅笔法的触发条件与每次实际尝试，列出成功失败的具体日期与证据，不要将行动规则算成尝试。',request_context=ctx,tags=['行动'])
  dump('before.json',r.text)
 finally:await m.close()
asyncio.run(run())
