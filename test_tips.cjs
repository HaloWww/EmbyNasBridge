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

;(async()=>{
 const nodes={},timers=[];
 function element(tag){
   return {...node(),tag,isConnected:true,dataset:{},get firstChild(){return this.children[0]},
     replaceChildren(){this.children=[]},querySelectorAll(){return []},scrollIntoView(){}};
 }
 const data={now:100,watch:'OK',events:[{level:'info',code:'TEST-771',detail:'step',stamp:99}],
   tasks:[{code:'TEST-771',h:'h',mode:'inbox',src:'LTX',phase:'local',progress:{detail:'copy',pct:43,since:90}}]};
 const dom={document:{getElementById:id=>nodes[id]??=element(id),createElement:element,createTextNode:text=>({textContent:text}),addEventListener(){}},
  fetch:async()=>({ok:true,json:async()=>data}),setTimeout:f=>timers.push(f)};
 vm.runInNewContext(js+';state={tasks:[]};show()',dom);
 await new Promise(r=>setImmediate(r));
 function flat(n){return [n,...(n.children||[]).flatMap(flat)]}
 assert(flat(nodes.log).some(n=>n.tag==='progress'&&n.value===43));
 assert(flat(nodes.log).some(n=>n.tag==='pre'&&n.textContent.includes('TEST-771')));
 data.tasks[0].phase='done';delete data.tasks[0].progress;
 await timers.shift()();
 assert(flat(nodes.log).some(n=>n.textContent==='核对 Emby 收录'));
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
 vm.runInNewContext("changes.LTX_REPLACE='yes';changes.REMOVE_QB_AFTER_IMPORT='yes'",dom);
 finishCheck({status:'valid'});await saving;
 assert(!submitted && nodes.msg.textContent.includes('变化'));
 console.log('PASS stale changes never submitted after cookie validation');
 console.log('PASS preview switch read, cancel, enable, disable');
 console.log('PASS cookie UI: malformed, pending, valid, non-echo, clear');
 console.log('PASS panel live progress and automatic completion update');
})().catch(e=>{console.error(e);process.exitCode=1});
