from rank import *
from evaluate import ask
data=read('extra')
hits={q:score(q,xs)[:8] for q,xs in data.items()}
dump('extrahits.json',hits)
import concurrent.futures
with concurrent.futures.ThreadPoolExecutor(3) as pool:
 answers=list(pool.map(ask,enumerate((29,q,xs) for q,xs in hits.items())))
dump('extraanswers.json',answers)
for i,row in enumerate(answers):print(i+1,row['answer'])
