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
 console.log('PASS ED2K alias, ownership, changed files and duplicate cleanup');
})().catch(e=>{console.error(e);process.exitCode=1});
