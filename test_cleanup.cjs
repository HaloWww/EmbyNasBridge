const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('fs');
const h='c'.repeat(40),nonce='d'.repeat(32);
const ed2k='ed2k://|file|ABC-103-LTX.mp4|6250|'+'a'.repeat(32)+'|/';
let claim=new Map(),deleted=0,created=0,path,report,reason;
const sandbox={
  document:{querySelector:()=>({})},localStorage:{setItem:(k,v)=>claim.set(k,String(v)),getItem:k=>claim.get(k),removeItem:k=>claim.delete(k)},
  TextEncoder, xunlei:{tasks:{
    create:async o=>{created++;assert.equal(o.req.url,ed2k);assert.equal(o.opts.name,'ABC-103-LTX.mp4');path=o.opts.path;return {id:'712'}},
    detail:async()=>({id:'712',status:'done',meta:{opts:{path},res:{files:[{name:'index.html',size:6250,status:'done',path:''}]}}}),
    delete:async o=>{assert.equal(o.id,'712');assert.equal(o.deleteFiles,true);deleted++;return {deleted:true}}
  }}
};
vm.runInNewContext(fs.readFileSync('agent.js','utf8').replace('run();',''),sandbox);
for(const name of ['4k688.com@112726_01-10MU.mp4','112626_01-10MU.mp4'])assert.equal(sandbox.splitVideo([{name}]),false);
assert.equal(sandbox.splitVideo([{name:'112626_01-10MU-part2.mp4'}]),true);
for(const name of ['免費註冊即可觀賞影片,還等什麼,快加入吧!.mp4','点击观看 uun59.com.mp4']){
  assert(sandbox.discardableClip({name,size:37447885}));
  assert(!sandbox.discardableClip({name,size:44000000}));
  assert(!sandbox.discardableClip({name:'ABC-123-'+name,size:37447885}));
}
const prefixParts=['489155.com@FC2PPV-5030655-1.mp4','FC2PPV-5030655-2.mp4'].map(name=>({name,size:123456789}));
assert.equal(sandbox.numberedParts(prefixParts).length,2);
assert.equal(sandbox.numberedParts([prefixParts[0],{name:'FC2PPV-5030656-2.mp4'}]),null);
{
const feature={name:'TEST-123.mp4',size:5265457001,status:'done'};
const short=[{name:'TEST-123-Food.mp4',size:19790105,status:'done'},
  {name:'TEST-123-HD.mp4',size:76391254,status:'done'}];
const set=[...short,feature];
assert.equal(sandbox.chooseFiles(set,null).length,0);
const approved=sandbox.chooseFiles(set,null,true);
assert.equal(approved.length,1);
assert.equal(approved[0].name,feature.name);
assert(sandbox.completeSeries(set,approved));
assert(!sandbox.completeSeries(set,[feature]));
for(const change of [{name:'TEST-123-CD2.mp4'},{size:150000000},{download:false},{status:'waiting'}]){
  const changed=[feature,short[0],{...short[1],...change}];
  assert(!sandbox.chooseFiles(changed,null,true).length);
  assert(!sandbox.completeSeries(changed,approved));
}
for(const suffix of ['.mp4.001','.part01.rar','.ogm','.unknown']){
  const part={name:'TEST-123'+suffix,size:2**31};
  assert(sandbox.unhandledMedia(part));
  assert(!sandbox.completeSeries([feature,part],[feature]));
}
}
let files;
sandbox.api=async p=>{
 if(p.op==='plan')files=p.files;
 if(p.op==='cleaned'){report=p.deleted;reason=p.reason}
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
 assert.equal(reason,'folder');
 assert.equal(deleted,0);assert.equal(report,false);
 path=original;
 await sandbox.job({...p,receiptOnly:true});
 assert.equal(reason,'receipt');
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
 assert.equal(sandbox.splitVideo([{name:'SKY-247 黄金天使 Vol.22 中文标题.mp4'}]),false);
 assert.equal(sandbox.splitVideo([{name:'SKY-247 Vol.22.mp4'}]),true);
 assert.equal(sandbox.splitVideo([{name:'MKBD-S77.iso'}]),false);
 assert.equal(sandbox.ed2kFile(ed2k.replace('ABC-103-LTX.mp4','MKBD-S77.iso')).name,'MKBD-S77.iso');
 assert.equal(sandbox.discardableClip({name:'extra.iso',size:500}),false);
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
 const receipts=[],observed=[];
 const before=deleted;
 sandbox.api=async r=>{
   if(r.op==='progress'){observed.push(r);return {checkSlow:true}} // Legacy NAS cannot trigger a deletion.
   assert.equal(r.op,'yieldReceipt');
   receipts.push(r.deleted);return {accepted:true};
 };
 claim.set(slot,'712');
 sandbox.xunlei.tasks.detail=async()=>running;
 await sandbox.job({...active});
 assert(observed.at(-1).active&&!observed.at(-1).paused);
 sandbox.xunlei.tasks.detail=async()=>({...running,status:'pause'});
 await sandbox.job({...active});
 assert(!observed.at(-1).active&&observed.at(-1).paused);
 claim.set(slot,'222');
 await sandbox.job({...active});
 assert(!observed.at(-1).paused);
 claim.set(slot,'712');
 sandbox.xunlei.tasks.detail=async()=>({...running,status:'wait'});
 await sandbox.job({...active});
 assert(!observed.at(-1).active&&!observed.at(-1).paused);
 sandbox.xunlei.tasks.detail=async()=>running;
 await sandbox.job({...active});
 assert(observed.at(-1).active);
 assert.equal(deleted,before);
 assert.equal(claim.get(slot),'712');
 claim.set('yield-'+permit,'pending:712');
 sandbox.xunlei.tasks.detail=async()=>{throw Error('task_not_found')};
 await sandbox.job(pending);
 assert.deepEqual(receipts,[true]);
 assert.equal(deleted,before);
 console.log('PASS legacy slow responses cannot delete active downloads');
 const dotted=[{name:'.ABC-123_4K.mp4',size:7854321,status:'done'},{name:'.ABC-123_4K.ass',size:1234,status:'done'}];
 let hidden;
 sandbox.xunlei.tasks.detail=async()=>({...running,status:'done',meta:{opts:{path:original},res:{files:dotted}}});
 sandbox.api=async p=>{if(p.op==='plan')hidden=p.files;return {native:true,turn:true}};
 await sandbox.job({...active,ed2k:null});
 assert.deepEqual(Array.from(hidden,f=>f.name),['ABC-123_4K.mp4','ABC-123_4K.ass']);
 assert.equal(hidden[1].original,dotted[1].name);
 const token='7'.repeat(32);
 claim.set(slot,'712');
 const zero={...running,progress:{downloaded:0}};
 sandbox.xunlei.tasks.detail=async()=>zero;
 sandbox.api=async r=>{
   if(r.op==='progress')return {checkSlow:'requeue-v2'};
   if(r.op==='yieldPermit'){
     assert.equal(r.protocol,'requeue-v2');
     assert.equal(r.total,6250);assert.equal(r.received,0);return {permit:token,limit:204800,maxReceived:0};
   }
   assert.equal(r.op,'yieldReceipt');receipts.push(r.deleted);guarded=r.protectedProgress;finalReceived=r.protectedReceived;return {accepted:true};
 };
 let calls=0,guarded,finalReceived;
 sandbox.xunlei.tasks.detail=async()=>++calls===3?{...zero,status:'done'}:zero;
 await sandbox.job({...active});
 assert.equal(deleted,before);
 assert.equal(receipts.at(-1),false);
 calls=0;
 sandbox.xunlei.tasks.detail=async()=>++calls===3?{...zero,progress:{downloaded:1}}:zero;
 await sandbox.job({...active});
 assert.equal(deleted,before);
 assert.equal(receipts.at(-1),false);
 assert.equal(guarded,true);
 assert.equal(finalReceived,1);
 const respond=sandbox.api;
 sandbox.api=async r=>{
   const res=await respond(r);
   return r.op==='yieldPermit'?{...res,limit:10}:res;
 };
 calls=0;
 sandbox.xunlei.tasks.detail=async()=>++calls===3?{...zero,progress:{downloaded:3000}}:zero;
 await sandbox.job({...active});
 assert.equal(deleted,before);
 assert.equal(receipts.at(-1),false);
 assert.equal(guarded,true);
 sandbox.api=respond;
 // Positive initial detail never asks for a permit.
 let permitted=0;
 sandbox.api=async r=>{if(r.op==='yieldPermit')permitted++;return respond(r)};
 sandbox.xunlei.tasks.detail=async()=>running;
 await sandbox.job({...active});
 assert.equal(permitted,0);
 assert.equal(deleted,before);
 // Missing/latest non-integer counters also fail closed.
 calls=0;
 sandbox.xunlei.tasks.detail=async()=>++calls===3?{...zero,progress:{}}:zero;
 await sandbox.job({...active});
 assert.equal(deleted,before);
 // An old server's permissive cap must never authorize deletion.
 sandbox.api=async r=>{const res=await respond(r);return r.op==='yieldPermit'?{...res,maxReceived:5625}:res};
 sandbox.xunlei.tasks.detail=async()=>zero;
 await sandbox.job({...active});
 assert.equal(deleted,before);
 assert.equal(guarded,true);
 sandbox.api=respond;
 sandbox.xunlei.tasks.detail=async()=>zero;
 sandbox.xunlei.tasks.delete=async opt=>{assert.equal(opt.id,'712');assert.equal(opt.deleteFiles,true);deleted++;return {deleted:true}};
 await sandbox.job({...active});
 assert.equal(deleted,before+1);
 assert.equal(receipts.at(-1),true);
 assert.equal(claim.has(slot),false);
 console.log('PASS slow requeue checks ownership, completion and receipt');
 const ad={name:'promo.url',status:'wait',download:true,size:209};
 const poster={name:'cover.jpg',status:'done',download:true,size:216846};
 const media={name:'heydouga4030-1603.mp4',status:'done',download:true,size:2556860689};
 const bt={...running,size:2557077744,progress:{downloaded:2557077535},
   meta:{opts:{path:original},res:{files:[ad,poster,media]}}};
 const inspect=files=>sandbox.attachmentsOnly({...bt,meta:{...bt.meta,res:{files}}});
 assert(inspect([ad,poster,media]));
 const gallery={...poster,name:'gallery_0356.rar',size:7581112};
 const photos=[{...ad,name:'2.jpg',size:362460},{...ad,name:'6.jpg',size:310848}];
 const galleryMain={...media,name:'Heyzo-0356-Example 3 前編.mp4',size:2294794622};
 assert(inspect([galleryMain,...photos,gallery]));
 assert(inspect([galleryMain,{...gallery,status:'wait'},{...ad,name:'link.mht'}]));
 for(const bad of [{...gallery,name:'gallery.part01.rar'},{...gallery,name:'movie.rar'},
   {...gallery,size:20*1024**2},{...gallery,name:'gallery_0356.r01'}]){
   assert(!inspect([galleryMain,...photos,bad]));
 }
 assert(!inspect([{...galleryMain,status:'wait'},...photos,gallery]));
 bt.meta.res.files.push(gallery,...photos);
 for(const extra of ['unfinished.srt','other.mkv','part.rar','part.001','mystery.bin']){
   assert(!inspect([ad,media,{...ad,name:extra}]));
 }
 assert(!inspect([ad,{...media,download:false}]));
 assert(!inspect([ad,{...media,status:'running'}]));
 assert(!inspect([{...ad,size:2**24},media]));
 assert(!inspect([{...ad,path:'..'},media]));
 assert(!sandbox.attachmentsOnly({...bt,status:'pause'}));
 const request={...active,ed2k:null,probeClips:true};
 claim.set(slot,'712');
 sandbox.xunlei.tasks.detail=async()=>bt;
 let plan,cleaned;
 sandbox.api=async r=>{
   if(r.op==='progress')return {};
   if(r.op==='finish'){assert.equal(r.mediaOnly,true);return {turn:true}}
   if(r.op==='plan'){plan=r;return {native:true}}
   assert.equal(r.op,'cleaned');cleaned=r.deleted;return {};
 };
 await sandbox.job({...request,probeClips:false});
 assert(!plan);
 await sandbox.job(request);
 assert(plan.mediaOnly);
 assert.equal(plan.files.length,1);
 assert.equal(plan.files[0].i,2);
 assert.equal(plan.files[0].name,media.name);
 const clean={...request,action:'cleanup',files:[media]};
 await sandbox.job(clean);
 assert.equal(cleaned,false);
 clean.files[0]={...media,mediaOnly:true};
 bt.meta.res.files.push({...ad,name:'missing.ass'});
 await sandbox.job(clean);
 assert.equal(cleaned,false);
 bt.meta.res.files.pop();
 await sandbox.job(clean);
 assert.equal(cleaned,true);
 console.log('PASS completed media at 99%, incomplete URL ignored only on verified SMB handoff and cleanup');
})().catch(e=>{console.error(e);process.exitCode=1});

assert(sandbox.matchesEd2kName({name:'ABC-123.mp4'},h,'ABC-123(1).mp4'));
assert(!sandbox.matchesEd2kName({name:'ABC-123.mp4'},h,'ABC-124(1).mp4'));
assert(!sandbox.matchesEd2kName({name:'ABC-123.mp4'},h,'ABC-123(1).avi'));
assert(sandbox.matchesEd2kName({name:'中文.mp4'},h,h+'.mp4'));
const pair=[1,2].map(i=>({name:'heydouga4030-1635-'+i+'.wmv',size:2400000000}));
assert.equal(sandbox.numberedParts(pair).length,2);
assert.equal(sandbox.numberedParts([pair[0],{...pair[1],name:'heydouga4030-1635-2.mp4'}]),null);
assert(!sandbox.completeSeries(pair,[pair[1]]));
assert(!sandbox.splitVideo([{name:'Kirari Vol 3 – Example (MKD-03).avi'}]));
assert(sandbox.splitVideo([{name:'Kirari Vol 3 – Example (MKD-04).avi'}]));
const feature={name:'ABC-123.mp4',size:2900000000};
assert.equal(sandbox.chooseFiles([feature,{name:'UUE29.mp4',size:65753642}],null).length,1);
assert.equal(sandbox.chooseFiles([feature,{name:'ABC-123-2.mp4',size:65753642}],null).length,0);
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
