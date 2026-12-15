from trial import *
qs=['灰杉笔记当初是为了安排日程才做的吗，最早取了什么名字？','灰杉笔记去重修好以后，是不是已经决定上线？','蓝杉笔记找到旧材料以后，现在又在用了吗？','摄影展报名表交过了，我最终有参展吗？填表叫什么？','吉他现在每星期固定哪几天练什么？请排除每天的热身。','晨跑下周需要提高训练量吗？','哪些时候怕评价写不下去，写五分钟粗稿后依然没有继续？给出日期。','铅笔法只要用就管用吗？具体试了几回？','灰杉笔记正式发版的版本号是多少？','晨跑下周的目标公里数具体是多少？']
async def go():
 m=MemoryEngine()
 await m.initialize()
 data={}
 try:
  for q in qs:
   res=await m.recall_async(bank_id=bank,query=q,request_context=ctx,max_tokens=7200,question_date=dt(89),tags=tags(q),prefer_observations=True)
   data[q]=[x.text for x in res.results[:40]]
  dump('extra.json',data)
 finally:await m.close()
if __name__=='__main__':asyncio.run(go())
