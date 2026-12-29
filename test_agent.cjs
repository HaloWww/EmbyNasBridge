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
    const total=files[Number(target.split(':')[1])].size;
    return new Response(data,{status:206,headers:{'Content-Length':data.length,'Content-Range':'bytes '+start+'-'+end+'/'+total}})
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
 const span=32*1024*1024;
 for(const fallback of [false,true]){
   const length=span*3+57;
   files[0].size=length;
   let position=0,active=0,peak=0,release;
   const gate=new Promise(resolve=>{release=resolve});
   const realFetch=sandbox.fetch;
   sandbox.fetch=async (url,opts)=>{
     if(fallback&&opts.headers.Range==='bytes='+2*span+'-'+(3*span-1))throw Error('range limit');
     return realFetch(url,opts);
   };
   const next=()=>position===length?{done:true}:{index:0,offset:position,window:3,
     size:Math.min(4194304,length-position),batchSize:Math.min(span,length-position)};
   sandbox.api=async (p,data)=>{
     if(p.op==='plan')return {};
     if(p.op==='next')return next();
     assert.equal(p.offset,position);
     active++;peak=Math.max(peak,active);
     position+=data.byteLength;
     const result=next();
     if(active===(fallback?2:3))release();
     await gate;
     active--;
     return result;
   };
   const watchdog=setTimeout(()=>{throw Error('missing concurrent uploads')},5000);
   try{await sandbox.job({h,nonce:'a'.repeat(32),tid:'15'})}finally{clearTimeout(watchdog)}
   assert.equal(position,length);assert(peak<=3&&peak>=2);
   assert.equal(active,0);
   sandbox.fetch=realFetch;
 }
 console.log('PASS bounded pipeline and 4 MiB fallback');
 files.splice(0,files.length,...['ad.mp4','banner.txt','main.mkv','small.mp4','page.html'].map(
   (name,i)=>({name,status:'done',size:[13,99,51,15,1][i]})));
 let pulled=[];
 sandbox.xunlei.tasks.file.access=async({fileIndex})=>{pulled.push(fileIndex);return {url:'mock:'+fileIndex}};
 sandbox.api=async(p,data)=>{
   if(p.op==='plan'){assert.equal(p.mainOnly,true);assert.deepEqual(Array.from(p.files,f=>f.name),['main.mkv']);return {}}
   if(p.op==='next')return {index:0,offset:0,size:51};
   assert.equal(p.op,'chunk');assert.equal(p.index,0);assert.equal(data.length,51);return {done:true};
 };
 await sandbox.job({h,nonce:'a'.repeat(32),tid:'15'});
 assert.deepEqual(pulled,[2]);
 files[2].status='wait';
 sandbox.api=async p=>{assert.equal(p.op,'error');assert.equal(p.reason,'files')};
 await sandbox.job({h,nonce:'a'.repeat(32),tid:'15'});
 assert.deepEqual(pulled,[2]);
 console.log('PASS 5-file torrent, read only the largest video, reject unfinished main');
 for(const names of [['FC2PPV-4949097-1-C.mp4','FC2PPV-4949097-2-C.mp4'],['FC2-PPV-4856696_1.mp4','FC2-PPV-4856696_2.mp4'],['ABC-123.mp4','ABC-123-B.mp4']]){
   assert(sandbox.splitVideo(names.map(name=>({name}))));
 }
 assert(!sandbox.splitVideo([{name:'ABC-123.mp4'},{name:'ad.mp4'}]));
 assert.deepEqual(Array.from(sandbox.chooseFiles([{name:'ad.mp4',size:10},{name:'main.mp4',size:99},{name:'main.zh.srt',size:2}]),f=>f.name),['main.mp4','main.zh.srt']);
 const sequence=['FC2PPV-4949097-2-C.mp4','ad.mp4','FC2PPV-4949097-1-C.mp4'].map((name,i)=>({name,i,size:i===1?12:90000000,status:'done'}));
 const ordered=sandbox.numberedParts(sequence);
 assert.deepEqual(Array.from(ordered,f=>f.i),[2,0]);
 assert(sandbox.completeSeries(sequence,ordered));
 assert(!sandbox.completeSeries(sequence,ordered.slice(0,1)));
 for(const name of ['FC2PPV-4949097-4-C.mp4','FC2PPV-4949097-2-C.mp4','other.mp4','other.srt','FC2PPV-4949098-3-C.mp4']){
   assert.equal(sandbox.numberedParts([...sequence,{name,size:40000000}]),null);
 }
 assert.equal(sandbox.numberedParts(sequence.slice(1)),null);
 const oldFiles=files.splice(0,files.length,...sequence);
 let planSeen=false;
 sandbox.api=async p=>{
   assert.equal(p.op,'plan');
   assert.equal(p.mainOnly,false);
   assert.deepEqual(Array.from(p.files,f=>f.i),[2,0]);
   planSeen=true;
   return {native:true};
 };
 await sandbox.job({h,nonce:'a'.repeat(32),tid:'15'});
 assert(planSeen);
 files.splice(0,files.length,...oldFiles);
 console.log('PASS ordered split plan, original indices and exclusion of ads');
 const failures=[];
 sandbox.api=async p=>{assert.equal(p.op,'error');failures.push(p.reason)};
 for(const ed2k of [true,false]){
   sandbox.xunlei.tasks.detail=async()=>({status:'error'});
   await sandbox.job({h,nonce:'a'.repeat(32),tid:'15',ed2k});
 }
 sandbox.xunlei.tasks.detail=async()=>({status:'done',meta:{opts:{path:'wrong'}}});
 await sandbox.job({h,nonce:'a'.repeat(32),tid:'15'});
 assert.deepEqual(failures,['ed2k','torrent','path']);
 sandbox.xunlei.tasks.create=async()=>{throw Error('storage_failed: unavailable')};
 await sandbox.job({h,nonce:'e'.repeat(32),tid:''});
 assert.equal(failures.at(-1),'storage');
 assert(!items.has('claim-'+'e'.repeat(32)));
 sandbox.xunlei.tasks.create=async()=>{throw {code:'storage_failed'}};
 await sandbox.job({h,nonce:'e'.repeat(32),tid:''});
 assert.equal(failures.at(-1),'storage');
 assert(!items.has('claim-'+'e'.repeat(32)));
 let attempted=0;
 sandbox.xunlei.tasks.create=async()=>{attempted++;throw Error('unknown outcome')};
 for(let i=0;i<2;i++)await sandbox.job({h,nonce:'e'.repeat(32),tid:''});
 assert.equal(attempted,1);assert.equal(failures.at(-1),'pending');
 console.log('PASS explicit storage failure unlocks retry, unconfirmed creation does not');
 const task={h,nonce:'a'.repeat(32),tid:'15'};
 const reports=[];
 sandbox.api=async p=>{reports.push(p)};
 const scheduled={...task,scheduler:true,ed2k:'redacted'};
 let downloadedBytes=50;
 sandbox.xunlei.tasks.detail=async()=>({status:'running',size:5000,progress:{downloaded:downloadedBytes},meta:{opts:{path}}});
 for(let i=0;i<6;i++)await sandbox.job({...scheduled});
 assert.equal(reports.length,1);
 assert.equal(reports[0].pct,1);
 assert(!('ed2k' in reports[0]));
 downloadedBytes++;
 await sandbox.job({...scheduled});
 assert.equal(reports.length,2,'changed bytes must be reported even within one percentage point');
 vm.runInNewContext('for(const v of progressAck.values())v.at-=11000',sandbox);
 await sandbox.job({...scheduled});
 assert.equal(reports.length,3,'refresh a stalled task');
 downloadedBytes++;
 sandbox.api=async()=>{throw Error('no ack')};
 await assert.rejects(sandbox.job({...scheduled}),/no ack/);
 sandbox.api=async p=>{reports.push(p)};
 await sandbox.job({...scheduled});
 assert.equal(reports.length,4,'unacknowledged reports must be retried');
 sandbox.api=async()=>({jobs:[],waited:true});
 await sandbox.tick();
 assert.equal(vm.runInNewContext('progressAck.size',sandbox),0);
 sandbox.api=async p=>{reports.push(p)};
 console.log('PASS acknowledged progress deduplication, refresh, changed bytes and failed delivery');
 for(const downloaded of [0,5,null,undefined,-1,NaN]){
   sandbox.xunlei.tasks.detail=async()=>({status:'error',size:10,progress:{downloaded}});
   await sandbox.job({...task,ed2k:true});
   const r=reports.at(-1);
   assert.equal(r.reason,'ed2k');assert.equal(r.total,10);
   if([0,5].includes(downloaded))assert.equal(r.received,downloaded);
   else assert(!('received' in r));
 }
 sandbox.xunlei.tasks.detail=async()=>{throw {code:'task_not_found'}};
 await sandbox.job(task);
 assert.equal(reports.at(-1).reason,'missing');
 const transient=async()=>{throw Error('unavailable')};
 for(let i=0;i<2;i++){
   sandbox.xunlei.tasks.detail=transient;
   for(let n=0;n<2;n++)await assert.rejects(sandbox.job(task),/unavailable/);
   if(!i){
     sandbox.xunlei.tasks.detail=async()=>({status:'running',size:100,meta:{opts:{path}}});
     await sandbox.job(task);
     assert.equal(reports.at(-1).pct,0);
   }
 }
 await sandbox.job(task);
 assert.equal(reports.at(-1).reason,'detail');
 console.log('PASS error byte reporting, missing task and transient detail retries');
 const main={name:'TEST-123.mp4',status:'done',size:23};
 sandbox.xunlei.tasks.detail=async()=>({status:'done',meta:{opts:{path},res:{files:[main]}}});
 sandbox.fetch=async()=>new Response(new Uint8Array(23),{status:206,
   headers:{'Content-Length':'23','Content-Range':'bytes 0-22/24'}});
 const stage=async p=>{
   if(p.op==='plan')return {};
   if(p.op==='next')return {index:0,offset:0,size:23};
   if(p.op==='error')reports.push(p);
   else assert.fail('unexpected '+p.op);
 };
 sandbox.api=stage;
 for(let i=0;i<2;i++)await assert.rejects(sandbox.job(task),/Invalid file range/);
 await sandbox.job(task);
 assert.equal(reports.at(-1).reason,'transfer');
 sandbox.fetch=async()=>new Response(new Uint8Array(23),{status:206,
   headers:{'Content-Length':'23','Content-Range':'bytes 0-22/23'}});
 sandbox.api=async p=>p.op==='chunk'?transient():stage(p);
 for(let i=0;i<4;i++)await assert.rejects(sandbox.job(task),/unavailable/);
 console.log('PASS range total mismatch stopped, NAS disconnection kept retryable');
 const creates=[],gates=[];
 const jobs=['1','2','3'].map(c=>({h:c.repeat(40),nonce:c.repeat(32),tid:''}));
 sandbox.xunlei.tasks.create=async opts=>{
   creates.push(opts.opts.path);
   return await new Promise(resolve=>gates.push(resolve));
 };
 sandbox.api=async p=>p.op==='poll'?{jobs}:{};
 sandbox.xunlei.tasks.detail=async()=>({status:'running'});
 await sandbox.tick();await sandbox.tick();
 assert.equal(creates.length,3);assert.equal(new Set(creates).size,3);
 gates.forEach((release,i)=>release({id:String(31+i)}));
 await new Promise(resolve=>setImmediate(resolve));
 sandbox.api=async p=>p.op==='poll'?{jobs:[{...jobs[0],tid:'31'}],waited:true}:{};
 for(let i=0;i<6;i++)await sandbox.tick();
 assert.equal(await sandbox.tick(),2000);
 sandbox.api=async p=>({jobs:[],waited:true});
 assert.equal(await sandbox.tick(),0);
 console.log('PASS three parallel creations and no re-submission while running');
 console.log('One task, resumed after interruption at 32 MiB, video + subtitle passed')
})().catch(e=>{console.error(e);process.exitCode=1});
