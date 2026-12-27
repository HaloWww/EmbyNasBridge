const fs=require('fs'),assert=require('node:assert/strict'),vm=require('node:vm');
const [url,key,h]=process.argv.slice(2);
let path,count=0,breakOnce=true,retryAt=0;
const files=[{name:"ABC-123.mp4",size:4194337,status:'done'},{name:"ABC-123.zh.srt",size:41,status:'done'}];
const items=new Map();
const sandbox={crypto:globalThis.crypto,TextEncoder,AbortController,Uint8Array,setTimeout,clearTimeout,
  document:{querySelector:()=>({})},localStorage:{getItem:k=>items.get(k),setItem:(k,v)=>items.set(k,v),removeItem:k=>items.delete(k)},
  xunlei:{tasks:{
    create:async o=>{count++;path=o.opts.path;assert.equal(o.req.url,'magnet:?xt=urn:btih:'+h);return {id:'15'}},
    detail:async()=>({id:'15',status:'done',meta:{opts:{path},res:{files}}}),
    file:{access:async({fileIndex})=>({url:'mock:'+fileIndex})}}},
  fetch:async (target,opts)=>{
    if(target===url)return fetch(target,opts);
    const [start,end]=opts.headers.Range.slice(6).split('-').map(Number);
    if(start&&breakOnce){breakOnce=false;throw Error('test interruption')}
    if(start)retryAt=start;
    const data=new Uint8Array(end-start+1).fill(target==='mock:0'?65:66);
    return new Response(data,{status:206,headers:{'Content-Length':data.length,'Content-Range':'bytes '+start+'-'+end+'/9999999'}})
  }};
const agent=fs.readFileSync('agent.js','utf8').replace('http://192.168.8.10:8765/thunder',url).replace('__AGENT_KEY__',key).replace('run();','');
vm.runInNewContext(agent,sandbox);
(async()=>{
 const poll=()=>sandbox.api({op:'poll'});
 await assert.rejects(sandbox.job(await poll()),/test interruption/);
 await sandbox.job(await poll());
 assert.equal(count,1);assert.equal(retryAt,4194304);assert.equal((await poll()).h,undefined);
 console.log('One task, resumed after interruption at 4 MiB, video + subtitle passed')
})().catch(e=>{console.error(e);process.exitCode=1});
