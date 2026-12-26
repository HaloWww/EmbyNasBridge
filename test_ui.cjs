const vm=require('node:vm'),assert=require('node:assert/strict');
const source=require('node:fs').readFileSync('nas.user.js','utf8');
const id='7'.repeat(36), code='TEST-101';
const row=(name,hash)=>({dataset:{},href:'magnet:?xt=urn:btih:'+hash.repeat(40)+'&dn='+name,innerText:name,closest:()=>null});
async function run(type){
  const data={url:'http://localhost:8765',token:'x'.repeat(32)};
  const button={},calls=[],prompts=[];
  const write=()=>{throw Error('unexpected clipboard write')};
  const clipboard={writeText:write};
  const ctx={URL,unsafeWindow:{navigator:{clipboard}},crypto:{randomUUID:()=>id},setTimeout:f=>setImmediate(f),
    GM_getValue:k=>data[k],GM_setValue:(k,v)=>data[k]=v,GM_deleteValue:k=>delete data[k],
    GM_registerMenuCommand(){},GM_xmlhttpRequest:r=>{calls.push(JSON.parse(r.data));r.onload({responseText:'{"phase":"queued"}'})},
    location:{hostname:'javdb.com'},alert(){},prompt:q=>{prompts.push(q);return '2'},
    document:{querySelector:q=>q.includes('first-block')?{innerText:code,after(){}}:{querySelectorAll:()=>[row('A','a'),row('B','b')]},createElement:()=>button}};
  ctx.GM_openInTab=url=>{
    assert(url.includes('/movie/TEST-101#'));
    if(type!=='timeout')vm.runInNewContext(source,{...ctx,location:{hostname:'ltxlib.dpdns.org',pathname:'/movie/'+code,hash:'#bridge='+id},
      document:{addEventListener(){},removeEventListener(){},title:type==='404'?'404 NOT FOUND':code,querySelector:()=>({querySelectorAll:q=>q.includes('copy-btn')?type.startsWith('copy')?[{title:code+'-LTX',innerText:'复制 磁力',click:()=>clipboard.writeText(row(type==='copywrong'?code+'0':code,'c').href)}]:[]:q==='h1,h2'?[]:[row(type==='wrong'?code+'0':code,'c')]})}});
    return {close(){}};
  };
  await vm.runInNewContext(source,ctx);
  if(type==='copy'){
    let summary='';
    ctx.GM_xmlhttpRequest=r=>{assert(r.url.endsWith('/tasks'));r.onload({responseText:'[]'})};
    ctx.alert=m=>{summary=m};
    await button.onclick({isTrusted:true,shiftKey:true});
    assert(summary.includes('LTX 磁力 1 条'),summary);
    console.log('PASS copy-only dry run');
    return;
  }
  await button.onclick({isTrusted:true});
  assert.equal(clipboard.writeText,write);
  assert.equal(calls.length,1);
  assert.equal(calls[0].src,(type==='hit'||type==='copyauto')?'LTX':'JavDB');
  assert(calls[0].magnet.includes(((type==='hit'||type==='copyauto')?'c':'b').repeat(40)));
  assert.equal(prompts.length,(type==='hit'||type==='copyauto')?0:1);
  console.log('PASS',type);
}
(async()=>{for(const k of ['hit','404','wrong','timeout','copy','copyauto','copywrong'])await run(k)})();
