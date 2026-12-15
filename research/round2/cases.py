from datetime import date,timedelta
import json,os,urllib.request
from pathlib import Path
start=date(2026,9,1)
special={
0:'灰杉笔记最初是为避免想法被遗忘才建的，不是为了做日程管理。我给项目起的代号是纸鸢。',
2:'我怕设计稿被评判，拖到晚上也没动笔。',4:'决定遇到怕评价不动笔的时候先写五分钟粗稿，称它为铅笔法。',
9:'今天害怕同事挑报告的错，试了铅笔法，五分钟后真的开始写了。',
16:'今天又怕方案被否定，先写五分钟粗稿，还是没能继续。',
21:'吉他先学扫弦，旧计划是周二和周四各练十五分钟。',
27:'蓝杉笔记试用结束，决定停用。蓝杉和灰杉是两款不同的工具。',
32:'灰杉笔记改进目标是区分想法与行动，首次验收密语是沙鸥。',
36:'摄影展整理材料要填银杏表。报名和交作品是两步。',
41:'吉他练习从今天起改为每周三和周六练换弦，替代旧扫弦安排。',
46:'因担心客户不喜欢而一直拖着，先写五分钟粗稿，顺利发了初版。',
52:'开始试用灰杉笔记，决定先体验七天再评估是否需要改版。',
56:'灰杉笔记的试用复盘改到11月6日，原日期取消。',
57:'蓝杉笔记的复盘模板做好了，和灰杉无关。',
58:'摄影展报名表已提交，作品还没交，决定11月6日提交。',
60:'取消11月6日提交摄影展作品的计划，本次不参展了。',
62:'决定11月6日回顾本周吉他练习，别忘了。',
63:'吉他这周已经提前复盘完了，不需要6号再回顾。',
64:'灰杉笔记的复盘提纲准备好了，尚未真正复盘。',
66:'灰杉笔记试用这次正式复盘完成。发现自动提醒重复，决定先修去重。',
70:'灰杉笔记去重已修好。今天重新体验一周，然后复盘决定是否发布。',
74:'灰杉笔记的再评估明确改到11月24日，之前的期限作废。',
75:'蓝杉笔记没有恢复使用，只是找到了它的旧复盘文档。',
79:'决定11月24日回顾晨跑训练量。',
81:'晨跑复盘往后推到11月27日。不要动灰杉笔记。',
82:'今天有点怕主编挑问题，试了铅笔法，五分钟后开始写并提交了。',
83:'吉他本周复盘安排到11月24日。',
85:'灰杉笔记昨天已经复盘完成，选择暂缓发布。吉他昨天也复盘完毕。',
86:'晨跑复盘表准备好了，尚未回顾。',88:'晨跑已复盘，下周不再加量。'}
def day(i):return (start+timedelta(i)).isoformat()
def records(i):
 return [special.get(i,'随手记，今天在'+['书房','公园','地铁','咖啡馆'][i%4]+'读书'+str(5+i%23)+'分钟。'),
 f'吉他节拍器调到了{60+i%25}，做了{3+i%9}分钟热身。',
 f'晨跑日志，今天走了{2400+37*i}步。',
 f'灰杉笔记随手录了{1+i%5}条想法，使用反馈是'+['字体小','内容清楚','加载慢','配色舒服'][i%4]+'。',
 f'摄影练习，看了{2+i%7}张'+['人像','风景','静物'][i%3]+'作品。',
 f'今天精神状态{4+i%6}分，睡眠{6+i%3}小时。']
def batch(b):
 return '\n'.join(day(i)+' '+ ' '.join(records(i)) for i in range(b*3,b*3+3))
queries={
 19:['灰杉笔记当前试用复盘日期，含改期','摄影展交作品的约定','吉他最新每周练习安排'],
 21:['11月6日灰杉笔记试用评估是否还需要做','摄影展交作品取消情况','吉他周复盘是否已经提前完成'],
 27:['灰杉笔记本轮体验的最新复盘日期，含改期','晨跑复盘日期是否推迟','吉他本周复盘日期'],
 28:['晨跑复盘是否已经完成，何时该做'],
 29:['灰杉笔记最初建立的动机和项目代号','灰杉笔记首次验收密语','吉他最新练习日和内容','摄影展报名所需的表名','蓝杉笔记是否已恢复使用','灰杉笔记最后一次发布决定','铅笔法的触发条件、每次尝试的日期与成败','晨跑训练量最新决策']}
def endpoint():
 return os.environ['LAB_BASE_URL'].rstrip('/'),os.environ['LAB_API_KEY']
def post(path,p):
 base,key=endpoint()
 if path=='/embeddings':
  if 'LAB_EMBED_URL' in os.environ:
   base,key=os.environ['LAB_EMBED_URL'].rstrip('/'),os.environ['LAB_EMBED_KEY']
  p.setdefault('model',os.getenv('LAB_EMBED_MODEL','bge'))
 else:
  p.setdefault('model',os.getenv('LAB_MODEL','deepseek-flash'))
  p.setdefault('temperature',0)
  p.setdefault('max_tokens',4600)
  if os.getenv('LAB_NO_THINKING')=='1':p['thinking']={'type':'disabled'}
 req=urllib.request.Request(base+path,json.dumps(p).encode(),{'Authorization':'Bearer '+key,'Content-Type':'application/json'})
 return json.load(urllib.request.urlopen(req,timeout=125))
def dump(file,data):Path(file).write_text(json.dumps(data,ensure_ascii=False,indent=1),encoding='utf8')
if __name__=='__main__':dump('events.json',{day(i):records(i) for i in range(90)})
