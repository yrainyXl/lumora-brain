const {ProspectiveMemoryManager:M}=require('./manager.js'), fs=require('node:fs')
;(async()=>{
const t=Date.parse('2026-12-21T06:00:00+08:00')
const put=(m,at=t,recurring=false)=>m.register({triggerAt:at, triggerType:'time_based',importance:1,recurring,content:'回顾试用'})
const count=async(m,now)=> (await m.check({now})).length
let m=new M(), out={}
await put(m)
out.once=[await count(m,t-1),await count(m,t),await count(m,t+1)]
await put(m);out.missed=await count(m,t+86400000)
let a=await put(m);m.remove(a.id);out.cancel=await count(m,t)
a=await put(m);m.remove(a.id);await put(m,t+2);out.move=[await count(m,t),await count(m,t+2)]
m=new M();await put(m);m=new M();out.restart=await count(m,t)
await put(m,t,true);out.recurring=[await count(m,t),await count(m,t+1)]
m=new M();await put(m);await put(m);out.duplicate=await count(m,t)
if(fs.existsSync('vec.json')){
let [cue,...queries]=JSON.parse(fs.readFileSync('vec.json'))
out.context=[]
for(let queryEmbedding of queries){
m=new M({generateEmbeddings:async()=>({embeddings:[cue]})})
await m.register({triggerType:'context_based',cueText:'cue',importance:1})
out.context.push((await m.check({queryEmbedding})).length)
}}
console.log(JSON.stringify(out))
})()
