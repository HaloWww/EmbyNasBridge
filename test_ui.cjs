const vm=require('node:vm'),assert=require('node:assert/strict');
const source=require('node:fs').readFileSync('nas.user.js','utf8');
const id='7'.repeat(36);
const row=(name,hash)=>({dataset:{},href:'magnet:?xt=urn:btih:'+hash.repeat(40)+'&dn='+name,innerText:name,closest:()=>null});
async function run(type){
  const code=type.endsWith('ed')&&type!=='blocked'?'SONE-892':'YMDD-504';
  const data={url:'http://localhost:8765',token:'x'.repeat(32)};
  const calls=[],prompts=[],items=[row('A','a'),row('B','b')];
  let bar,sync,opened=0,launched='',has=type!=='absent'&&type!=='late';
  const ed='ed2k://|file|'+code+'-LTX.mp4|123456|'+ '1'.repeat(32)+'|/';
  for(const item of items)item.after=b=>item.button=b;
  const el=()=>({style:{},click(){launched=this.href},contains:()=>false,setAttribute(){},children:[],append(...a){this.children.push(...a)},remove(){this.isConnected=false},isConnected:true});
  const event={isTrusted:true,preventDefault(){},stopPropagation(){}};
  const write=()=>{throw Error('unexpected clipboard write')};
  const clipboard={writeText:write};
  const ctx={URL,MutationObserver:class{constructor(f){sync=f}observe(){}disconnect(){}},unsafeWindow:{navigator:{clipboard}},crypto:{randomUUID:()=>id},setTimeout:f=>setImmediate(f),
    GM_getValue:k=>data[k],GM_setValue:(k,v)=>data[k]=v,GM_deleteValue:k=>delete data[k],
    GM_registerMenuCommand(){},GM_xmlhttpRequest:r=>{
      const data=JSON.parse(r.data);
      calls.push({path:r.url,body:data});
      let value=r.url.endsWith('/status')?{count:type==='hit'?0:1,versions:[type==='existing'?'LTX':'普通版'],ltx:type==='existing'}:{phase:'queued'};
      r.onload({responseText:JSON.stringify(value)})
    },
    location:{hostname:'javdb.com'},alert(){},prompt:q=>{prompts.push(q);return '2'},
    document:{getElementById:()=>null,querySelector:q=>q.includes('first-block')?{innerText:code,after(b){bar=b}}:null,querySelectorAll:q=>q.startsWith('a,button')?(has?[{innerText:'想看破解版'}]:[]):items,createElement:el}};
  ctx.GM_openInTab=url=>{
    opened++;assert(url.includes('/movie/'+code+'#'));
    if(type!=='timeout')vm.runInNewContext(source,{...ctx,location:{hostname:'ltxlib.dpdns.org',pathname:'/movie/'+code,hash:'#bridge='+id},
      document:{addEventListener(){},removeEventListener(){},body:{innerText:type==='missing'?'x'.repeat(400)+'未找到与「YMDD-504」匹配的作品':type==='different'?'未找到与「YMDD-5040」匹配的作品':''},title:type==='blocked'?'403 Forbidden':type==='404'?'404 NOT FOUND':code,querySelector:()=>({querySelectorAll:q=>q.includes('ed2k')?(type==='ed'?[{dataset:{ed2k:ed}}]:[]):q.includes('copy-btn')?type.startsWith('copy')?[{title:code+'-LTX',innerText:type==='copyed'?'复制 ED2K':'复制 磁力',click:()=>clipboard.writeText(type==='copyed'?ed:row(type==='copywrong'?code+'0':code,'c').href)}]:[]:q==='h1,h2'||type==='ed'||type.startsWith('copy')?[]:[row(type==='wrong'?code+'0':code,'c')]})}});
    return {close(){}};
  };
  await vm.runInNewContext(source,ctx);
  assert.equal(clipboard.writeText,write);
  assert.equal(calls.length,1);
  assert(calls[0].path.endsWith('/status'));
  const [library,ltx,actions]=bar.children;
  assert(library.textContent.includes(type==='hit'?'未入库':type==='existing'?'LTX':'普通版'));
  assert.equal(opened,0);
  if(type==='late'){assert(items[0].button);has=true;sync()}
  if(type!=='existing'&&has){
    assert.equal(actions.children.length,1);
    await actions.children[0].onclick(event);
    assert.equal(opened,1);
    assert.equal(clipboard.writeText,write);
  }
  if(type==='ed'||type==='copyed'){
    assert.equal(launched,ed);assert.equal(calls.length,1);console.log('PASS ED2K via local protocol only',type);return;
  }
  if(type==='blocked')assert(ltx.textContent.includes('访问受限'));
  if(type==='404'||type==='missing')assert(ltx.textContent.includes('没有对应资源'));
  if(type==='timeout')assert(ltx.textContent.includes('超时'));
  if(type==='existing'){
    assert.equal(actions.children.length,0);
    console.log('PASS LTX already in Emby');
    return;
  }
  const useLtx=['hit','copyauto','different','late'].includes(type);
  if(useLtx){
    assert.equal(actions.children.length,1);
    if(type!=='late')assert(!items[0].button);
  }else{
    assert(items.every(i=>i.button));
    const btn=items[1].button;
    assert.equal(btn,items[1].button);
    await btn.onclick(event);
  }
  assert.equal(calls.length,2);
  assert(calls[1].path.endsWith('/add'));
  assert.equal(calls[1].body.src,useLtx?'LTX':'JavDB');
  assert(calls[1].body.magnet.includes((useLtx?'c':'b').repeat(40)));
  console.log('PASS page signal, no auto submit, selected row:',type);
}
(async()=>{for(const k of ['absent','late','ed','copyed','hit','missing','different','404','blocked','wrong','timeout','copyauto','copywrong','existing'])await run(k)})();
