const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const js=fs.readFileSync('panel.html','utf8').split('<script>')[1].split('</script>')[0];
const events={},node=()=>({children:[],append(...a){this.children.push(...a)},setAttribute(k,v){this[k]=v},classList:{toggle(){}},getBoundingClientRect(){return {top:100}}});
const ctx={document:{getElementById:node,createElement:node,addEventListener:(k,v)=>events[k]=v}};
const {groups,tips,addHelp}=vm.runInNewContext(js+';({groups,tips,addHelp})',ctx);
const fields=Object.assign({},...groups.map(g=>g[2]));
assert.deepEqual(Object.keys(tips).sort(),Object.keys(fields).sort());
for(const [k,label] of Object.entries(fields)){
 const box=node(),input=node();
 addHelp(box,input,k,label);
 const [line,tip]=box.children,button=line.children[1];
 assert.equal(input['aria-describedby'],tip.id);
 assert(tip.hidden&&tip.textContent.length>10);
 box.onpointerenter({pointerType:'mouse'});assert(!tip.hidden);
 box.onpointerleave();assert(tip.hidden);
 button.onclick();assert(!tip.hidden);
 events.keydown({key:'Escape'});assert(tip.hidden);
 button.onclick();button.onclick();assert(tip.hidden);
}
console.log('PASS',Object.keys(fields).length,'tips: hover, leave, toggle, Esc, accessible descriptions');
assert.match(tips.SLOW_MINUTES,/2 倍、4 倍、8 倍/);
assert.match(tips.SLOW_MINUTES,/0 字节/);
assert.match(tips.SLOW_REQUEUE,/暂缓删除/);
assert.match(tips.SLOW_REQUEUE,/至少 2 次.*32 MiB 或 1%.*重新计时/);
assert.match(tips.SLOW_KIB,/分钟均速.*十分之一.*8 KiB\/s/);
assert.match(tips.MAX_DOWNLOADS,/留一路可让位/);

;(async()=>{
 const nodes={},timers=[],polls=[];
 function element(tag){
   return {...node(),tag,isConnected:true,dataset:{},get firstChild(){return this.children[0]},
     replaceChildren(...items){this.children=items},querySelectorAll(){return []}};
 }
 const data={now:100,watch:'OK',events:[{level:'info',code:'TEST-771',detail:'step',stamp:99}],
   tasks:[{code:'TEST-771',h:'h',mode:'inbox',src:'LTX',phase:'local',created:90,progress:{detail:'copy',pct:43,since:90}},
          {code:'TEST-771',h:'j',mode:'new',src:'JavDB',phase:'waiting',created:80,createdEstimated:true,speedKiB:0,slowSeconds:301,moves:3,slowMinutes:12,retryMinutes:12},
          {code:'TEST-772',h:'k',mode:'new',src:'JavDB',phase:'queued',created:null,rotation:'moved',moves:2,slowMinutes:3,retryMinutes:6}],total:24};
 const pageTwo={code:'TEST-773',h:'l',mode:'new',src:'JavDB',phase:'done',created:40,moves:3,protectedMinutes:30};
 let delay;
 const responses=async (path,init)=>{
   assert.equal(path,'/settings/live');
   const req=JSON.parse(init.body);polls.push(req);
   const tasks=(req.page?[pageTwo]:data.tasks).filter(t=>t.code.includes(req.search)).map(t=>({
     ...t,events:req.opened.includes(t.h)?[{...data.events[0],code:t.code,detail:'only-'+t.h}]:undefined
   }));
   const result={...data,page:req.page,tasks,events:req.showAll?data.events:[]};
   if(delay)await delay;
   return {ok:true,json:async()=>result};
 };
 const dom={document:{getElementById:id=>nodes[id]??=element(id),createElement:element,createTextNode:text=>({textContent:text}),addEventListener(){}},
  fetch:responses,setTimeout:f=>{timers.push(f);return f},clearTimeout:f=>{const i=timers.indexOf(f);if(i>=0)timers.splice(i,1)}};
 vm.runInNewContext(js+';state={tasks:[]};show()',dom);
 await new Promise(r=>setImmediate(r));
 function flat(n){return [n,...(n.children||[]).flatMap(flat)]}
 assert(flat(nodes.log).some(n=>n.tag==='progress'&&n.value===43));
 const list=nodes.log.children.at(-1),trace=nodes.log.children.find(n=>n.tag==='details');
 const [first,second,unknown]=list.children;
 assert(flat(second).some(n=>n.textContent==='0 KiB/s · 连续低速 5 分 1 秒'));
 assert(flat(unknown).some(n=>n.textContent==='已让位 2 次 · 下次下载有进度时等 6 分钟，0 字节等 3 分钟'));
 assert(flat(second).some(n=>n.textContent==='已让位 3 次 · 多次让位延长等待 · 低速等待 12 分钟'));
 Object.assign(data.tasks[1],{slowMinutes:30,protectedMinutes:30,guarding:true,speedKiB:110});
 delete data.tasks[1].retryMinutes;
 await timers.shift()();
 assert(flat(second).some(n=>n.textContent==='已让位 3 次 · 高进度保护 · 仍有明显进展，暂缓删除 · 保护结束后重新等待 30 分钟'));
 Object.assign(data.tasks[1],{slowMinutes:3,speedKiB:0});
 delete data.tasks[1].guarding;delete data.tasks[1].protectedMinutes;
 await timers.shift()();
 assert(flat(second).some(n=>n.textContent==='已让位 3 次 · 低速等待 3 分钟'));
 console.log('PASS stalled rate, repeated moves, waiting thresholds and progress protection');
 assert.equal(first.firstChild.tag,'time');
 assert.equal(first.firstChild.dateTime,new Date(90000).toISOString());
 assert.match(first.firstChild.firstChild.textContent,/^\d\d:\d\d:\d\d$/);
 assert(flat(second.firstChild).some(n=>n.textContent.includes('首条日志')));
 assert.equal(unknown.firstChild.textContent,'触发时间未知');
 const taskToggle=entry=>flat(entry).find(n=>n.className==='task-toggle');
 const log=entry=>entry.children.at(-1);
 assert(log(first).hidden&&log(second).hidden&&!polls[0].opened.length&&!polls[0].showAll);
 taskToggle(first).onclick();taskToggle(second).onclick();
 assert.equal(timers.length,1);
 await timers.shift()();
 assert.deepEqual(polls.at(-1).opened,['h','j']);
 assert(!log(first).hidden&&!log(second).hidden&&log(unknown).hidden);
 assert(log(first).textContent.endsWith('only-h')&&log(second).textContent.endsWith('only-j'));
 assert.equal(taskToggle(first)['aria-controls'],log(first).id);
 assert.equal(taskToggle(first)['aria-expanded'],'true');
 const firstLog=log(first);
 firstLog.scrollTop=45;firstLog.scrollHeight=200;
 data.tasks[0].phase='done';delete data.tasks[0].progress;
 data.tasks.reverse();data.tasks[1].created=120;data.tasks[1].createdEstimated=false;
 await timers.shift()();
 assert(flat(nodes.log).some(n=>n.textContent==='核对 Emby 收录'));
 assert.equal(second.firstChild.dateTime,new Date(120000).toISOString());
 assert.strictEqual(log(list.children.at(-1)),firstLog);
 assert(!firstLog.hidden&&firstLog.scrollTop===45);
 taskToggle(second).onclick();trace.open=true;trace.ontoggle();
 await timers.shift()();
 assert(polls.at(-1).showAll&&trace.children[1].textContent.includes('TEST-771'));
 assert.deepEqual(polls.at(-1).opened,['h']);
 assert(log(second).hidden&&!firstLog.hidden);
 const next=flat(nodes.log).find(n=>n.textContent==='下一页');
 const prev=flat(nodes.log).find(n=>n.textContent==='上一页');
 next.onclick();await timers.shift()();
 assert.equal(list.children.length,1);
 assert(!flat(list.firstChild).some(n=>/已让位|低速等待|高进度保护/.test(n.textContent)));
 assert(log(list.firstChild).hidden);
 await timers.shift()();
 assert.deepEqual(polls.at(-1).opened,[]);
 prev.onclick();await timers.shift()();
 assert(list.children.every(row=>log(row).hidden));
 let resolvePoll;
 delay=new Promise(r=>resolvePoll=r);
 const inflight=timers.shift()();
 const search=flat(nodes.log).find(n=>n.type==='search');
 search.value='772';search.oninput();
 assert.equal(timers.length,0);
 resolvePoll();await inflight;delay=null;
 await timers.shift()();
 assert.equal(list.children.length,1);
 assert(flat(list).some(n=>n.textContent==='TEST-772'));
 data.tasks=[{code:'TEST-999',h:'x',emptyId:'77',src:'JavDB',mode:'new',phase:'waiting',error:'zero'}];
 data.emptyCount=1;
 flat(nodes.log).find(n=>n.textContent==='待补链接 (0)').onclick();
 await timers.shift()();
 assert(polls.at(-1).onlyEmpty);
 const draft=flat(list).find(n=>n.type==='text');
 draft.value='magnet:?xt=urn:btih:'+'1'.repeat(40);
 await timers.shift()();
 assert.equal(flat(list).find(n=>n.type==='text'),draft);
 dom.confirm=()=>true;
 let action;
 dom.fetch=async(path,init)=>{assert.equal(path,'/settings/resolve-empty');action=JSON.parse(init.body);return {ok:true,json:async()=>({changed:1})}};
 await flat(nodes.log).find(n=>n.textContent==='提交已填链接').onclick();
 assert.equal(action.action,'replace');assert.equal(action.items[0].link,draft.value);
 flat(list).find(n=>n.type==='checkbox').checked=true;
 await flat(nodes.log).find(n=>n.textContent==='删除勾选任务').onclick();
 assert.equal(action.action,'delete');assert.equal(action.items[0].tid,'77');assert(!action.items[0].link);
 console.log('PASS zero-byte filter, persistent draft and selected operations');
 console.log('PASS local/estimated/unknown trigger times, independent inline logs, progress, reorder, paging and in-flight filter changes');
 timers.length=0;
 dom.clearTimeout=()=>{};
 const replies=[{status:'format',message:'格式错误'},{status:'pending',message:'正在核对'},{status:'valid',message:'已登录'}];
 dom.fetch=async path=>{assert.equal(path,'/settings/check-cookie');return {ok:true,json:async()=>replies.shift()}};
 const input=element('input'), box=element('div');
 dom.input=input;dom.box=box;
 vm.runInNewContext("state.configured=[];input.oninput=()=>{changes.JAVDB_COOKIE=input.value};bindCookie(box,input)",dom);
 const status=box.children[0];
 input.value='invalid';input.oninput();await timers.shift()();
 assert(status.textContent.includes('格式错误'));
 input.value='sid=sample';input.oninput();await timers.shift()();
 assert(status.textContent.includes('正在核对'));await timers.shift()();
 assert(status.textContent.includes('已登录')&&!status.textContent.includes('sample'));
 box.children[2].onclick();assert(status.textContent.includes('清除'));
 const calls=[];dom.row=element('p');
 dom.fetch=async(path,init)=>{
  assert.equal(path,'/settings/preview');const body=JSON.parse(init.body);calls.push(body);
  return {ok:true,json:async()=>({id:'7',name:'Test',scan:body.scan===true,changed:'scan' in body})};
 };
 await vm.runInNewContext("state.revision='r';previewSwitch(row)",dom);
 const toggle=dom.row.children[1];assert.equal(toggle['aria-checked'],'false');
 dom.confirm=()=>false;await toggle.onclick();assert.equal(calls.length,1);
 dom.confirm=()=>true;await toggle.onclick();assert.equal(toggle['aria-checked'],'true');
 assert.deepEqual(calls[1],{revision:'r',id:'7',before:false,scan:true});
 await toggle.onclick();assert.equal(toggle['aria-checked'],'false');
 let finishCheck,submitted=false;
 dom.fetch=async path=>{
  if(path==='/settings/check-cookie')return {ok:true,json:()=>new Promise(r=>finishCheck=r)};
  submitted=true;throw Error('stale draft submitted');
 };
 vm.runInNewContext("changes={JAVDB_COOKIE:'sid=sample'}",dom);
 const saving=nodes.save.onclick();
 await new Promise(resolve=>setImmediate(resolve));
 vm.runInNewContext("changes.LTX_REPLACE='yes'",dom);
 finishCheck({status:'valid'});await saving;
 assert(!submitted && nodes.msg.textContent.includes('变化'));
 console.log('PASS stale changes never submitted after cookie validation');
 console.log('PASS preview switch read, cancel, enable, disable');
 console.log('PASS cookie UI: malformed, pending, valid, non-echo, clear');
 console.log('PASS panel live progress and automatic completion update');
})().catch(e=>{console.error(e);process.exitCode=1});
