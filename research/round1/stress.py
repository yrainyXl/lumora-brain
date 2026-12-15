from cases import *
import json
noise.extend(['12-13 摄影展的海报配色想改改，还没决定','12-13 昨天已复盘另一款晨光阅读器，试用结束','12-13 上月试用决定该不该回顾，改天再想','12-13 尤克里里扫弦教程看完了，还没买教材','12-13 同事夸了我的方案，感觉不错','12-13 晨光笔记今天的颜色太亮，试用反馈记下','12-13 摄影展的报名材料装在哪个袋子比较好看','12-13 晨光笔记的复盘模板已经下载，不代表复盘了'])
if __name__=='__main__':
 from vectors import emb
 for mode in ['hard','hardfull']:
  selected=[]
  for name,h,q,*_ in items:
   d=history(h)
   ids=sorted(d,key=lambda i:float(emb(d[i][6:])@emb(q[6:],True)),reverse=True)
   selected.append(ids[:3] if mode=='hard' else list(d))
  json.dump(selected,open(mode+'.json','w'))
