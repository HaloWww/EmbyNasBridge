const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const h='a'.repeat(40),nonce='b'.repeat(32),tid='134',token='c'.repeat(32);
const req={action:'deleteV1',h,nonce,tid,token,historical:1,ed2k:true};
let slot=tid,status='error',received=0,allowed=true,id=tid,path='T:\\Downloads\\'+h;
let deleted=0,last,failAck=false,files=[],wholeTask=false;
const ctx={TextEncoder,document:{querySelector:()=>({})},
  localStorage:{getItem:()=>slot,setItem:(k,v)=>slot=v,removeItem:()=>slot=null},
  xunlei:{tasks:{
    detail:async()=>({id,status,progress:{downloaded:received},meta:{opts:{path},res:{files}}}),
    delete:async p=>{assert.equal(p.id,tid);assert.equal(p.deleteFiles,true);deleted++;return {deleted:true}}
  }}};
vm.runInNewContext(fs.readFileSync('agent.js','utf8').replace('run();',''),ctx);
ctx.api=async p=>{
 if(p.op==='deleteCheck')return {allowed,wholeTask};
 assert.equal(p.op,'deleteReceipt');last=p.result;
 if(failAck)throw Error('lost');
 return {accepted:true};
};
(async()=>{
 async function check(result){last='';await ctx.job(req);assert.equal(last,result)}
 slot='other';await check('claim');slot=tid;
 allowed=false;await check('blocked');allowed=true;
 id='other';await check('identity');id=tid;
 path+='x';await check('identity');path=path.slice(0,-1);
 for(status of ['running','downloading','done','wait'])await check('active');
 status='error';received=1;await check('active');received=0;
 assert.equal(deleted,0);
 failAck=true;await assert.rejects(ctx.job(req),/lost/);failAck=false;
 await check('deleted');assert.equal(deleted,1);assert.equal(slot,null);
 slot=tid;req.historical=2;received=1234;
 status='done';await check('active');assert.equal(deleted,1);
 status='running';files=[{name:'finished.mp4',status:'done'}];await check('active');files=[];
 path+='x';await check('identity');path=path.slice(0,-1);
 await check('deleted');assert.equal(deleted,2);
 slot=tid;req.wholeTask=true;status='done';files=[{name:'film.mp4',status:'done'}];
 await check('active');assert.equal(deleted,2);
 wholeTask=true;
 path+='x';await check('identity');path=path.slice(0,-1);
 files=[{name:'../escape.mp4'}];await check('files');assert.equal(deleted,2);
 files=[{name:'film.mp4',status:'done'},{name:'ad.txt'}];await check('deleted');assert.equal(deleted,3);
 console.log('PASS guarded deletion, lost acknowledgement and explicit whole-task grants');
})().catch(e=>{console.error(e);process.exitCode=1});
