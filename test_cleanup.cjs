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
 other.path='..\\outside';
 await sandbox.job(job);assert.equal(deleted,1);
 other.path='';
 await sandbox.job(job);assert.equal(deleted,2);assert.equal(report,true);
 console.log('PASS authorized torrent with extra files, traversal rejected');
 console.log('PASS ED2K alias, ownership, changed files and duplicate cleanup');
})().catch(e=>{console.error(e);process.exitCode=1});

const multi=[
 {name:'a.mp4',size:13890047,status:'done',i:0},
 {name:'other.mkv',size:15089082,status:'done',i:1},
 {name:'main.MP4',size:1523074778,status:'done',i:2},
 {name:'main.srt',size:414,status:'done',i:3}
];
assert.equal(sandbox.chooseFiles(multi,null)[0].i,2);
assert.equal(sandbox.chooseFiles(multi,null).length,1);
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
