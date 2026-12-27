const fs=require('fs'),assert=require('node:assert/strict'),vm=require('node:vm');
const [url,key,h]=process.argv.slice(2);
let reads=0,path,count=0,breakOnce=true,retryAt=0;
const files=[{name:"ABC-123.mp4",size:33554465,status:'done'},{name:"ABC-123.zh.srt",size:41,status:'done'}];
const items=new Map();
const sandbox={crypto:globalThis.crypto,TextEncoder,AbortController,Uint8Array,setTimeout,clearTimeout,
  document:{querySelector:()=>({})},localStorage:{getItem:k=>items.get(k),setItem:(k,v)=>items.set(k,v),removeItem:k=>items.delete(k)},
  xunlei:{tasks:{
    create:async o=>{count++;path=o.opts.path;assert.equal(o.req.url,'magnet:?xt=urn:btih:'+h);return {id:'15'}},
    detail:async()=>({id:'15',status:'done',meta:{opts:{path},res:{files}}}),
    file:{access:async({fileIndex})=>({url:'mock:'+fileIndex})}}},
  fetch:async (target,opts)=>{
    if(target===url){
      const header=JSON.parse(new TextDecoder().decode(opts.body.slice(0,opts.body.indexOf(10))));
      if(header.op==='chunk'&&header.offset&&breakOnce){breakOnce=false;throw Error('test interruption')}
      return fetch(target,opts);
    }
    const [start,end]=opts.headers.Range.slice(6).split('-').map(Number);
    reads++;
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
 // Interrupted tail is fetched once more, the committed 32 MiB is never re-read.
 assert.equal(reads,4);assert.equal(count,1);assert.equal(retryAt,33554432);assert.equal((await poll()).h,undefined);
 const total=4194304*9+17;
 files.splice(0,files.length,{name:'TEST-123.mp4',size:total,status:'done'});
 reads=0;
 let received=0;
 sandbox.api=async p=>{
   if(p.op==='plan')return {};
   if(p.op==='chunk'){
     assert.equal(p.offset,received);
     received+=Math.min(4194304,total-received);
   }
   return received===total?{done:true}:{index:0,offset:received,size:Math.min(4194304,total-received)};
 };
 await sandbox.job({h,nonce:'a'.repeat(32),tid:'15'});
 assert.equal(received,total);
 assert.equal(reads,2);
 console.log('PASS 10 sequential uploads from 2 contiguous reads');
 console.log('One task, resumed after interruption at 32 MiB, video + subtitle passed')
})().catch(e=>{console.error(e);process.exitCode=1});
