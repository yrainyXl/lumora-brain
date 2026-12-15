from testhi import *
async def inspect():
 m=MemoryEngine()
 await m.initialize()
 try:
  async with m._pool.acquire() as c:
   rows=await c.fetch("select text,document_id,fact_type,embedding::text as vec from memory_units where bank_id='sim2'")
   print(len(rows),rows[0]['document_id'],rows[0]['fact_type'],len(rows[0]['vec']))
   dump('units.json',[dict(x) for x in rows])
 finally:await m.close()
asyncio.run(inspect())
