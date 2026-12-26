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
