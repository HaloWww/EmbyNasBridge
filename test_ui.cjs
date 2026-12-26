const vm=require('node:vm'),assert=require('node:assert/strict');
const source=require('node:fs').readFileSync('nas.user.js','utf8');
const id='7'.repeat(36), code='YMDD-504';
const row=(name,hash)=>({dataset:{},href:'magnet:?xt=urn:btih:'+hash.repeat(40)+'&dn='+name,innerText:name,closest:()=>null});
async function run(type){
  const data={url:'http://localhost:8765',token:'x'.repeat(32)};
  const calls=[],prompts=[],items=[row('A','a'),row('B','b')];
  let bar,sync;
  for(const item of items)item.after=b=>item.button=b;
  const el=()=>({style:{},setAttribute(){},children:[],append(...a){this.children.push(...a)},remove(){this.isConnected=false},isConnected:true});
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
    document:{getElementById:()=>null,querySelector:q=>q.includes('first-block')?{innerText:code,after(b){bar=b}}:null,querySelectorAll:()=>items,createElement:el}};
  ctx.GM_openInTab=url=>{
    assert(url.includes('/movie/YMDD-504#'));
    if(type!=='timeout')vm.runInNewContext(source,{...ctx,location:{hostname:'ltxlib.dpdns.org',pathname:'/movie/'+code,hash:'#bridge='+id},
      document:{addEventListener(){},removeEventListener(){},body:{innerText:type==='missing'?'x'.repeat(400)+'未找到与「YMDD-504」匹配的作品':type==='different'?'未找到与「YMDD-5040」匹配的作品':''},title:type==='blocked'?'403 Forbidden':type==='404'?'404 NOT FOUND':code,querySelector:()=>({querySelectorAll:q=>q.includes('copy-btn')?type.startsWith('copy')?[{title:code+'-LTX',innerText:'复制 磁力',click:()=>clipboard.writeText(row(type==='copywrong'?code+'0':code,'c').href)}]:[]:q==='h1,h2'?[]:[row(type==='wrong'?code+'0':code,'c')]})}});
    return {close(){}};
  };
  await vm.runInNewContext(source,ctx);
  assert.equal(clipboard.writeText,write);
  assert.equal(calls.length,1);
  assert(calls[0].path.endsWith('/status'));
  const [library,ltx,actions]=bar.children;
  assert(library.textContent.includes(type==='hit'?'未入库':type==='existing'?'LTX':'普通版'));
  if(type==='blocked')assert(ltx.textContent.includes('访问受限'));
  if(type==='404'||type==='missing')assert(ltx.textContent.includes('没有对应资源'));
  if(type==='timeout')assert(ltx.textContent.includes('超时'));
  if(type==='existing'){
    assert.equal(actions.children.length,0);
    console.log('PASS LTX already in Emby');
    return;
  }
  const useLtx=['hit','copyauto','different'].includes(type);
  if(useLtx){
    assert.equal(actions.children.length,1);
    assert(!items[0].button);
    await actions.children[0].onclick(event)
  }else{
    assert.equal(actions.children.length,0);
    assert(items.every(i=>i.button));
    const btn=items[1].button;
    sync();assert.equal(btn,items[1].button);
    await btn.onclick(event);
  }
  assert.equal(calls.length,2);
  assert(calls[1].path.endsWith('/add'));
  assert.equal(calls[1].body.src,useLtx?'LTX':'JavDB');
  assert(calls[1].body.magnet.includes((useLtx?'c':'b').repeat(40)));
  console.log('PASS auto lookup, no auto submit, selected row:',type);
}
(async()=>{for(const k of ['hit','missing','different','404','blocked','wrong','timeout','copyauto','copywrong','existing'])await run(k)})();
