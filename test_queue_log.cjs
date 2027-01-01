// Driver for the same Agent /thunder entry and userscript menu used by the UI. No network or media.
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
const load=p=>fs.readFileSync(p,'utf8');
(async()=>{
 let mode='ok',calls=[],el={};
 const bridge={TextEncoder,AbortController,Uint8Array,Date,setTimeout,clearTimeout,
  document:{querySelector:()=>el},fetch:async()=>{if(mode==='lost')throw Error('private-filename');return {ok:true,json:async()=>mode==='ignored'?{turn:false}:{}}}};
 const a=load('agent.js').replace(/run\(\);\s*$/,'');
 vm.runInNewContext(a,bridge);
 const h='abc123'.repeat(6)+'abcd',p={op:'error',reason:'torrent',tid:'317',h,nonce:'not for log'};
 await bridge.api(p);bridge.log('Online | Waiting for NAS tasks');
 assert.match(el.textContent,/NAS 已接收.*磁力下载失败.*迅雷 ID 317.*Bridge abc123abc123/);
 assert.doesNotMatch(el.textContent,/not for log/);
 mode='ignored';await bridge.api(p);assert.match(el.textContent,/NAS 未接纳/);
 mode='lost';await assert.rejects(bridge.api({...p,reason:'private-name'}));assert.match(el.textContent,/NAS 回执未确认/);
 assert.doesNotMatch(el.textContent,/private-name|private-filename/);
 for(let i=0;i<55;i++)bridge.reportLog({...p,tid:String(1000+i)},'NAS 已接收');
 bridge.log('Online');assert.equal((el.textContent.match(/迅雷 ID/g)||[]).length,50);
 assert.doesNotMatch(el.textContent,/ID 1000 /);
 const src=load('nas.user.js'),start=src.indexOf("GM_registerMenuCommand('任务状态 / 重试'"),end=src.indexOf('const cacheKey=',start);
 let fn,answers,alerts,views;
 const ctx={connection:()=>({}),phaseText:x=>x,GM_registerMenuCommand:(_,f)=>fn=f,alert:s=>alerts.push(s),
   prompt:s=>{views.push(s);return answers.shift()},api:async(path,p)=>{
    calls.push([path,p]); if(path==='/retry')return {retried:1};
    const terminal=p.page===1;
    return {scope:'bridge_all',total:21,page:p.page,activeErrors:1,terminalWithError:1,rows:[{h:terminal?'old':'current',code:'TEST',src:'fixture',phase:terminal?'cancelled':'waiting',error:'example'}]};
   }};
 vm.runInNewContext(src.slice(start,end),ctx);
 answers=['n','1'];alerts=[];views=[];await fn();assert.deepEqual(calls.map(x=>x[0]),['/tasks','/tasks']);
 assert.match(views[0],/当前错误 1/);assert.match(views[1],/历史错误：example/);
 calls=[];answers=['1'];await fn();assert.equal(calls[1][0],'/retry');assert.equal(calls[1][1].h,'current');
 calls=[];ctx.api=async()=>[];await fn();assert.match(alerts.at(-1),/不能代表全库/);
 console.log('PASS Agent acknowledgement, rejection, lost reply, persistent-through-heartbeat history, bounded redaction; menu pagination, cancellation, active retry, old-service label');
})().catch(e=>{console.error(e);process.exitCode=1});
