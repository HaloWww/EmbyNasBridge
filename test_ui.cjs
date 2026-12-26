const vm=require('node:vm'),assert=require('node:assert/strict');
const source=require('node:fs').readFileSync('nas.user.js','utf8');
const id='7'.repeat(36), code='TEST-101';
const row=(name,hash)=>({dataset:{},href:'magnet:?xt=urn:btih:'+hash.repeat(40)+'&dn='+name,innerText:name,closest:()=>null});
async function run(type){
  const data={url:'http://localhost:8765',token:'x'.repeat(32)};
  const button={},calls=[],prompts=[];
  const ctx={URL,crypto:{randomUUID:()=>id},setTimeout:f=>setImmediate(f),
    GM_getValue:k=>data[k],GM_setValue:(k,v)=>data[k]=v,GM_deleteValue:k=>delete data[k],
    GM_registerMenuCommand(){},GM_xmlhttpRequest:r=>{calls.push(JSON.parse(r.data));r.onload({responseText:'{"phase":"queued"}'})},
    location:{hostname:'javdb.com'},alert(){},prompt:q=>{prompts.push(q);return '2'},
    document:{querySelector:q=>q.includes('first-block')?{innerText:code,after(){}}:{querySelectorAll:()=>[row('A','a'),row('B','b')]},createElement:()=>button}};
  ctx.GM_openInTab=url=>{
    assert(url.includes('/movie/TEST-101#'));
    if(type!=='timeout')vm.runInNewContext(source,{...ctx,location:{hostname:'ltxlib.dpdns.org',pathname:'/movie/'+code,hash:'#bridge='+id},
      document:{title:type==='404'?'404 NOT FOUND':code,querySelector:()=>({querySelectorAll:q=>q==='h1,h2'?[]:[row(type==='wrong'?code+'0':code,'c')]})}});
    return {close(){}};
  };
  await vm.runInNewContext(source,ctx);
  await button.onclick({isTrusted:true});
  assert.equal(calls.length,1);
  assert.equal(calls[0].src,type==='hit'?'LTX':'JavDB');
  assert(calls[0].magnet.includes((type==='hit'?'c':'b').repeat(40)));
  assert.equal(prompts.length,type==='hit'?0:1);
  console.log('PASS',type);
}
(async()=>{for(const k of ['hit','404','wrong','timeout'])await run(k)})();
