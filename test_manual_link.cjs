const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const script=fs.readFileSync('panel.html','utf8').split('<script>')[1].split('</script>')[0];
const node=()=>({children:[],value:'',append(...items){this.children.push(...items)},
  setAttribute(){},showModal(){this.open=true},close(){this.open=false},focus(){}});
const body=node(),calls=[];
const ctx={document:{body,createElement:node},api:async(a,p)=>calls.push([a,p]),msg(){},refresh(){},confirm:()=>false};
vm.runInNewContext(script.slice(script.indexOf('function formatSize('),script.indexOf('function msg('))+
  script.slice(script.indexOf(' function editLink('),script.indexOf(' function toggleEmpty(')),ctx);
(async()=>{
 for(const workerTid of ['','42']){
  ctx.editLink({code:'TEST-123',src:'JavDB',workerTid,h:'1'.repeat(40),resourceKind:'ED2K',sizeBytes:6614736350});
  const box=body.children.at(-1),[,current,choose,paste,preview,,,buttons]=box.children;
  assert.match(current.textContent,/普通版/);
  const [version]=choose.children,[input]=paste.children,send=buttons.children[1];
  assert(send.disabled);assert.equal(version.value,'JavDB');
  version.value='LTX';
  input.value='ed2k://|file|TEST-123.mp4|7360299303|'+'a'.repeat(32)+'|/';
  input.oninput();assert.match(preview.textContent,/6.855 GiB/);
  await send.onclick();
  assert.equal(box.open,!!workerTid);
  assert.equal(calls.length,1);
  assert.equal(calls[0][0],'manual-link');
  assert.equal(calls[0][1].src,'LTX');
  assert.equal(calls[0][1].discardOld,false);
 }
 console.log('PASS manual link dialog and active cancellation');
})().catch(e=>{console.error(e);process.exitCode=1});
