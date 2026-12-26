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
 console.log('PASS panel live progress and automatic completion update');
})().catch(e=>{console.error(e);process.exitCode=1});
