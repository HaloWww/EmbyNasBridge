const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const src=fs.readFileSync('agent.js','utf8').replace('run();','');
const h='a'.repeat(40),nonce='b'.repeat(32),prior='c'.repeat(32),path='T:\\Downloads\\'+h;
const job={h,nonce,tid:'',createOnce:true,previousClaims:[prior]};
let creates=0,checks=0,reason='',residue=false,issued=false;
function windowAgent(){
  const slots=new Map();
  const ctx={TextEncoder,document:{querySelector:()=>({})},
    localStorage:{getItem:k=>slots.get(k),setItem:(k,v)=>slots.set(k,v)},
    xunlei:{tasks:{
      detail:async({id})=>({id,status:'running',size:100,progress:{downloaded:4},meta:{opts:{path}}}),
      create:async()=>{creates++;return {id:'42'}}
    }}};
  vm.runInNewContext(src,ctx);
  ctx.api=async p=>{
    if(p.op==='error'){reason=p.reason;return {}}
    if(p.op==='createCheck'){
      checks++;
      if(residue)return {residue:true};
      if(issued)return {};
      issued=true;return {allowed:true};
    }
    assert.equal(p.op,'progress');
    throw Error('lost reply');
  };
  return {slots,start:()=>ctx.job({...job})};
}
(async()=>{
  const a=windowAgent(),b=windowAgent();
  a.slots.set('claim-'+prior,'81');
  await a.start();assert.equal(reason,'duplicate');assert.equal(checks,0);
  a.slots.clear();reason='';residue=true;
  await a.start();assert.equal(reason,'duplicate');assert.equal(creates,0);
  residue=false;
  const results=await Promise.allSettled([a.start(),b.start()]);
  assert.equal(results.filter(r=>r.status==='rejected'&&r.reason.message==='lost reply').length,1);
  assert.equal(creates,1);
  const winner=a.slots.size?a:b;
  await assert.rejects(winner.start(),/lost reply/);
  await windowAgent().start();
  assert.equal(creates,1);
  console.log('PASS: prior task, residue, competing agents, lost reply, empty localStorage');
})().catch(e=>{console.error(e);process.exitCode=1});
