const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('fs');
const h='c'.repeat(40),nonce='d'.repeat(32);
const ed2k='ed2k://|file|ABC-103-LTX.mp4|6250|'+'a'.repeat(32)+'|/';
let claim=new Map(),deleted=0,created=0,path,report;
const sandbox={
  document:{querySelector:()=>({})},localStorage:{setItem:(k,v)=>claim.set(k,String(v)),getItem:k=>claim.get(k),removeItem:k=>claim.delete(k)},
  TextEncoder, xunlei:{tasks:{
    create:async o=>{created++;assert.equal(o.req.url,ed2k);assert.equal(o.opts.name,'ABC-103-LTX.mp4');path=o.opts.path;return {id:'712'}},
    detail:async()=>({id:'712',status:'done',meta:{opts:{path},res:{files:[{name:'index.html',size:6250,status:'done',path:''}]}}}),
    delete:async o=>{assert.equal(o.id,'712');assert.equal(o.deleteFiles,true);deleted++;return {deleted:true}}
  }}
};
vm.runInNewContext(fs.readFileSync('agent.js','utf8').replace('run();',''),sandbox);
let files;
sandbox.api=async p=>{
 if(p.op==='plan')files=p.files;
 if(p.op==='cleaned')report=p.deleted;
 return {done:true};
};
(async()=>{
 const p={h,nonce,ed2k};
 await sandbox.job(p);
 assert.equal(created,1);assert.equal(deleted,0);assert.equal(files[0].name,'ABC-103-LTX.mp4');
 Object.assign(p,{action:'cleanup',files});
 const original=path;
 path='T:\\Downloads\\another';
 await sandbox.job(p);
 assert.equal(deleted,0);assert.equal(report,false);
 path=original;
 await sandbox.job({...p,receiptOnly:true});
 assert.equal(deleted,0);assert.equal(report,false);
 await sandbox.job({...p,files:[{...files[0],size:50}]});
 assert.equal(deleted,0);
 await sandbox.job(p);
 assert.equal(deleted,1);assert.equal(report,true);
 await sandbox.job(p);
 assert.equal(deleted,1);
 const slot='claim-'+nonce;
 claim.set(slot,'712');
 const other={name:'ad.mp4',size:42,status:'done'};
 const main={name:'main.mp4',size:1000,status:'done'};
 const list=[other,main,{name:'info.html',status:'done',size:12}];
 sandbox.xunlei.tasks.detail=async()=>({id:'712',status:'done',meta:{opts:{path:path+'\\BT'},res:{files:list}}});
 const job={h,nonce,tid:'712',action:'cleanup',files:[{...main,mainOnly:true}]};
 for(const bad of ['..\\outside','.. \\outside','foo\\..\\ads','\\root','D:\\temp','..','foo.','foo:stream']){
   other.path=bad;
   await sandbox.job(job);assert.equal(deleted,1);assert.equal(report,false);
 }
 other.path='';
 for(const name of ['main.zh.srt','FC2PPV-4949097-2-C.mp4']){
   list.push({name,size:5,status:'done'});
   await sandbox.job(job);assert.equal(deleted,1);assert.equal(report,false);
   list.pop();
 }
 for(const name of ['ABC-123A.mp4','ABC-123part2.mp4','ABC-123-13.mp4','ABC-123.mts','XYZ-456.mp4','ABC-123B.mp4']){
   list.push({name,size:900,status:'done'});
   await sandbox.job(job);assert.equal(deleted,1);assert.equal(report,false);
   list.pop();
 }
 const pair=[{name:'ABC-123.mp4',size:2e9},{name:'XYZ-456.mp4',size:1e9}];
 assert.equal(sandbox.chooseFiles(pair,null).length,0);
 assert.equal(sandbox.completeSeries(pair,[pair[0]]),false);
 assert.equal(sandbox.splitVideo([{name:'080826-101.mp4'}]),false);
 const realApi=sandbox.api;
 sandbox.api=async p=>{assert.equal(p.deleted,true);throw Error('lost acknowledgement')};
 await assert.rejects(sandbox.job(job),/lost acknowledgement/);
 assert.equal(claim.get(slot),'deleted:712');assert.equal(deleted,2);
 sandbox.xunlei.tasks.detail=async()=>assert.fail('must not inspect deleted task');
 sandbox.api=realApi;
 await sandbox.job(job);assert.equal(deleted,2);assert.equal(report,true);assert(!claim.has(slot));
 console.log('PASS lost cleanup acknowledgement retried once without deleting again');
 const errors=[];
 sandbox.api=async p=>{assert.equal(p.op,'error');errors.push(p.reason)};
 for(const name of ['..%2Ffoo.mp4','bad%00name.mp4','broken%ZZ.mp4','.hidden.mp4','bad%5Cname.mp4']){
   await sandbox.job({h,nonce,ed2k:ed2k.replace('ABC-103-LTX.mp4',name)});
   assert.equal(errors.at(-1),'files');assert.equal(created,1);assert(!claim.has(slot));
 }
 for(const files of [
   [{name:'index.html',size:6249}],
   [{name:'ABC-103-LTX.mp4',size:6251}],
   [{name:'ABC-104-LTX.mp4',size:6250}],
   [{name:'ABC-103-LTX.mp4',size:6250,download:false}],
   [{name:'ABC-103-LTX.mp4',size:6250},{name:'ad.txt',size:23}],
 ]){
   sandbox.xunlei.tasks.detail=async()=>({id:'712',status:'done',
     meta:{opts:{path},res:{files:files.map(f=>({...f,status:'done'}))}}});
   await sandbox.job({h,nonce,tid:'712',scheduler:true,ed2k});
   assert.equal(errors.at(-1),'files');
 }
 assert.equal(errors.length,10);
 console.log('PASS malformed ED2K links, size or name mismatch refused before reservation or transfer');
 console.log('PASS authorized torrent with extra files, traversal rejected');
 console.log('PASS ED2K alias, ownership, changed files and duplicate cleanup');
 const permit='1'.repeat(32);
 const active={h,nonce,tid:'712',scheduler:true,ed2k};
 const pending={...active,action:'yieldReceipt',permit};
 const running={id:'712',status:'running',size:6250,progress:{downloaded:30},meta:{opts:{path:original},res:{files:[{name:'index.html'}]}}};
 let receipts=[],drop=false,detail=running;
 sandbox.api=async r=>{
   if(r.op==='progress')return {checkSlow:true};
   if(r.op==='yieldPermit')return {permit,limit:204800};
   assert.equal(r.op,'yieldReceipt');
   if(drop)throw Error('lost receipt');
   receipts.push(r.deleted);return {accepted:true};
 };
 sandbox.xunlei.tasks.detail=async()=>detail;
 const before=deleted;
 claim.set(slot,'712');
 for(detail of [{...running,status:'done'},{...running,status:'paused'},{...running,id:'345'},
      {...running,meta:{opts:{path:original+'-other'}}},{...running,progress:{downloaded:6250}},
      {...running,meta:{opts:{path:original},res:{files:[{name:'..\\outside'}]}}}]){
   await sandbox.yieldSlow(active);
 }
 detail=running;
 claim.set(slot,'444');
 await sandbox.yieldSlow(active);
 assert.equal(deleted,before);
 claim.set(slot,'712');
 let attempts=0;
 sandbox.xunlei.tasks.detail=async()=>++attempts===1?running:{...running,status:'done'};
 await sandbox.yieldSlow(active);
 assert.deepEqual(receipts,[false]);
 assert.equal(deleted,before);
 sandbox.xunlei.tasks.detail=async()=>running;
 drop=true;
 await assert.rejects(sandbox.job({...active}),/lost receipt/);
 assert.equal(deleted,before+1);
 drop=false;
 await sandbox.job(pending);
 assert.equal(deleted,before+1);
 assert.deepEqual(receipts,[false,true]);
 assert(!claim.has(slot));
 assert(!claim.has('yield-'+permit));
 claim.set(slot,'712');
 claim.set('yield-'+permit,'pending:712');
 sandbox.xunlei.tasks.detail=async()=>{throw Error('task_not_found')};
 await sandbox.job(pending);
 assert.equal(receipts.at(-1),true);
 assert.equal(deleted,before+1);
 console.log('PASS slow task ownership, pause, completion race, delete-once and lost receipts');
})().catch(e=>{console.error(e);process.exitCode=1});

const multi=[
 {name:'a.mp4',size:13890047,status:'done',i:0},
 {name:'other.mkv',size:15089082,status:'done',i:1},
 {name:'main.MP4',size:1523074778,status:'done',i:2},
 {name:'main.srt',size:414,status:'done',i:3}
];
assert.equal(sandbox.chooseFiles(multi,null)[0].i,2);
assert.deepEqual(Array.from(sandbox.chooseFiles(multi,null),f=>f.i),[2,3]);
assert.equal(sandbox.chooseFiles(multi.slice(2),null).length,2);
assert.equal(sandbox.chooseFiles(multi,ed2k).length,4);
assert.equal(sandbox.chooseFiles([...multi,multi[2]],null).length,0);
assert.equal(sandbox.chooseFiles([...multi,{...multi[2],size:2e9,download:false}],null).length,0);
const root='T:\\Downloads\\'+h;
assert(sandbox.inTaskFolder(root+'\\BT',root,true));
for(const suffix of ['a','\\..','\\a\\b','\\a:stream','\\foo.'])
 assert(!sandbox.inTaskFolder(root+suffix,root,true));
assert(!sandbox.inTaskFolder(root+'\\BT',root,false));
console.log('PASS largest video, original index, tie, unselected, ED2K and folder boundaries');
