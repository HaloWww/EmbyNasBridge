const vm=require('node:vm'),assert=require('node:assert/strict');
const source=require('node:fs').readFileSync('nas.user.js','utf8');
const id='7'.repeat(36);
const row=(name,hash)=>({dataset:{},href:'magnet:?xt=urn:btih:'+hash.repeat(40)+'&dn='+name,innerText:name,closest:()=>null});
async function run(type){
  const negative=['under','wish','wishOnly','wishAndTag','absent','late'].includes(type);
  const code=type==='under'?'043026-100':type.startsWith('page')?'TEST-334':negative?'SONE-890':type==='missing'||type==='different'?'YMDD-504':'SONE-892';
  // Public JavDB metadata: bK9m1d has a category; mOyWN5 only has a request button with a counter.
  const marker={textContent:'LTX破解',getAttribute:()=>'/tags?c7=390'};
  let marked=!negative||type==='wishAndTag',watch;
  const panel={querySelectorAll(q){
    if(q==='.review-buttons a,.review-buttons button')return type.startsWith('wish')?
      [{textContent:type==='wishOnly'?'想看破解版':'想看破解版\n  2'}]:[{textContent:'想看'}];
    assert.equal(q,'.panel-block .value a[href*="/tags?"]');
    return marked?[marker]:[{textContent:'求LTX破解榜',getAttribute:()=>'/tags?c7=39'}];
  }};
  const data={url:'http://localhost:8765',token:'x'.repeat(32)};
  const calls=[],prompts=[],items=[row(code+'-LTX','a'),row('B','b')];
  let direct=0;
  let bar,sync,opened=0,closed=0,launched='',reads=0;
  const ed='ed2k://|file|'+code+'-LTX.mp4|123456|'+ '1'.repeat(32)+'|/';
  const rawEd=ed.replace('-LTX.mp4','.mp4%20LTX');
  const choice=(uri,label=code+'-LTX.mp4')=>({isConnected:true,innerText:label,getAttribute:()=>uri,getClientRects:()=>[{}]});
  const local=[choice(ed),choice(ed),choice(ed.replace(code,code+'0')),choice(ed.replace('-LTX','')),
    choice(ed,code+'0-LTX'),choice(ed.replace('-LTX','-LTX-4K').replace('1'.repeat(32),'2'.repeat(32)))];
  let copyListener,prevented=false,unsafeClicks=0;
  for(const item of items)item.after=b=>item.button=b;
  const el=tag=>({tag,style:{},click(){launched=this.href},contains:()=>false,setAttribute(){},children:[],append(...a){this.children.push(...a)},remove(){this.isConnected=false},isConnected:true});
  const event={isTrusted:true,preventDefault(){},stopPropagation(){}};
  const write=()=>{throw Error('unexpected clipboard write')};
  const clipboard={writeText:write};
  const ctx={URL,btoa,MutationObserver:class{constructor(f){this.f=f}observe(node){if(node===panel)watch=this.f;else sync=this.f}disconnect(){}},unsafeWindow:{navigator:type==='copyfallbacked'?{}:{clipboard}},crypto:{randomUUID:()=>id},setTimeout:f=>setImmediate(f),
    GM_getValue:k=>data[k],GM_setValue:(k,v)=>data[k]=v,GM_deleteValue:k=>delete data[k],
    GM_registerMenuCommand(){},GM_xmlhttpRequest:r=>{
      if(r.method==='GET'){
        direct++;
        assert.equal(r.url,'https://ltxlib.dpdns.org/movie/'+code);
        assert(!r.headers?.Authorization&&!r.data);
        assert.equal(r.redirect,'error');
        if(type==='timeout')return r.ontimeout();
        const status=type==='503'?503:type==='blocked'?403:type==='404'?404:200;
        return r.onload({status,finalUrl:r.url,responseText:type.startsWith('page')?'ED2K':'mock'});
      }
      const data=JSON.parse(r.data);
      calls.push({path:r.url,body:data});
      let value=r.url.endsWith('/status')?{count:type==='hit'?0:1,versions:[type==='existing'?'LTX':'普通版'],ltx:type==='existing'}:{phase:'queued'};
      r.onload({responseText:JSON.stringify(value)})
    },
    location:{hostname:'javdb.com',origin:'https://javdb.com'},alert(){},prompt:(q,v)=>{prompts.push([q,v]);return '2'},
    document:{getElementById:()=>null,querySelector:q=>q.includes('first-block')?{innerText:type==='under'?'043026_100':code,closest:q=>q==='.video-meta-panel'?panel:null,after(b){bar=b}}:null,
      querySelectorAll:q=>{reads++;if(q.includes('ed2k:'))return type==='pageempty'?[]:local;assert.equal(q,'.magnet-links a[href^="magnet:"]');return items},createElement:tag=>tag==='template'?{content:{
        textContent:type==='missing'?'未找到与「'+code+'」匹配的作品':'',
        querySelectorAll:q=>q.includes('ed2k')?(type==='ed'?[{dataset:{ed2k:rawEd}}]:[]):
          q.includes('magnet:')&&['hit','wrong','different','changed'].includes(type)?[row(type==='wrong'?code+'0':code,'c')]:[]
      }}:el(tag)}};
  ctx.GM_openInTab=(url,opts)=>{
    opened++;assert.equal(url,'https://ltxlib.dpdns.org/movie/'+code+'#bridge='+id);assert.equal(opts.active,false);
    if(type==='unavailable')throw Error('cannot open tab');
    if(type!=='timeout')vm.runInNewContext(source,{...ctx,location:{hostname:'ltxlib.dpdns.org',pathname:'/movie/'+code,hash:'#bridge='+id},
      document:{addEventListener(kind,f){copyListener=f},removeEventListener(){copyListener=null},
        activeElement:{tagName:'TEXTAREA',value:rawEd},body:{innerText:type==='503'?'Error 503 Backend.max_conn reached':type==='missing'?'x'.repeat(400)+'未找到与「'+code+'」匹配的作品':type==='different'?'未找到与「YMDD-5040」匹配的作品':''},title:type==='blocked'?'403 Forbidden':type==='404'?'404 NOT FOUND':code,querySelector:()=>({querySelectorAll:q=>q.includes('ed2k')?(type==='ed'?[{dataset:{ed2k:encodeURIComponent(rawEd)}}]:[]):q.includes('copy-btn')?type.startsWith('copy')?[
        {title:code+'.mp4 LTX',innerText:'复制 ED2K 并打开迅雷',click(){unsafeClicks++}},
        {title:code+'0.mp4 LTX',innerText:'复制 ED2K',click(){unsafeClicks++}},
        {title:type==='copyed'?code+'.mp4 LTX':code+'-LTX',innerText:type==='copyed'?'复制':type.endsWith('ed')?'复制 ED2K':'复制 磁力',
        click:()=>type==='copyfallbacked'?copyListener({preventDefault(){prevented=true}}):clipboard.writeText(type==='copyed'?rawEd:row(type==='copywrong'?code+'0':code,'c').href)}]:[]:q==='h1,h2'||type==='ed'||type.startsWith('copy')?[]:[row(type==='wrong'?code+'0':code,'c')]})}});
    return {close(){closed++}};
  };
  await vm.runInNewContext(source,ctx);
  assert.equal(clipboard.writeText,write);
  assert.equal(calls.length,1);
  assert(calls[0].path.endsWith('/status'));
  const [library,ltx,actions]=bar.children;
  assert(library.textContent.includes(type==='hit'?'未入库':type==='existing'?'LTX':'普通版'));
  const active=()=>actions.children.filter(x=>x.isConnected);
  const refresh=bar.children[3];
  assert.equal(direct,0);assert.equal(opened,0,'never visit LTXLib on page load');
  assert.equal(launched,'');
  if(type==='under'){
    assert.equal(calls[0].body.code,'043026-100');
    items[0].innerText='043026_100 1.86GB, 16 files';
    await items[0].button.onclick(event);
    assert.equal(calls.at(-1).body.code,'043026-100');
    assert.equal(calls.at(-1).body.sizeBytes,Math.ceil(1.86*1024**3));
    return;
  }
  if(negative){
    assert.equal(active().length,0);assert(items[0].button.isConnected);
    assert(!ltx.textContent.includes('有版本'));
    assert.equal(ltx.textContent,type.startsWith('wish')?'LTX：无破解版':'LTX：未标记');
    const stale=items[0].button;
    if(type==='late'){
      marked=true;watch();watch();
      assert.match(ltx.textContent,/有版本/);assert.equal(active().length,1);
      assert(!stale.isConnected);const button=active()[0];
      marked=false;watch();assert.equal(active().length,0);await button.onclick(event);
      assert(items[0].button.isConnected);
    }else{
      items[0].href='magnet:?xt=invalid';await stale.onclick(event);sync();assert(!stale.isConnected);
    }
    await refresh.onclick(event);
    assert.equal(direct,0);assert.equal(opened,0);assert(calls.every(x=>x.path.endsWith('/status')));
    if(type==='wish'){
      assert.equal(ltx.textContent,'LTX：无破解版');assert(items[1].button.isConnected);
      await items[1].button.onclick(event);
      assert.equal(calls.at(-1).body.src,'JavDB');assert.equal(opened,0);
    }
    console.log('PASS SONE-890: no LTXLib on load/refresh, wish is not availability:',type);return;
  }
  assert.match(ltx.textContent,/有版本/);assert.equal(reads,0);
  if(type==='existing'){
    assert.match(ltx.textContent,/跳过重复下载/);assert.equal(direct,0);assert.equal(active().length,0);console.log('PASS already in Emby; no lookup');return;
  }
  assert.equal(active().length,1);
  await active()[0].onclick({...event,isTrusted:false});assert.equal(opened,0);
  if(type==='ed'){
    await refresh.onclick(event);assert.equal(opened,0);assert.equal(active().length,1);
  }
  assert.match(active()[0].title,/虚拟机迅雷/);
  const beforeLookup=calls.length;
  assert.equal(direct,0);
  const pending=active()[0].onclick(event);
  if(type==='changed'){marked=false;watch()}
  await pending;
  assert.equal(direct,1);assert.equal(opened,0);assert.equal(closed,0);
  if(type.startsWith('page')){
    assert.equal(calls.length,beforeLookup);
    const choices=active().filter(b=>b.textContent.includes('虚拟机迅雷'));
    if(type==='pageempty'){assert.equal(choices.length,0);assert(active().some(b=>b.textContent==='改用网页获取'));return}
    assert.equal(choices.length,2);assert(choices[1].textContent.includes('4K'));
    await choices[1].onclick({...event,isTrusted:false});assert.equal(calls.length,beforeLookup);
    if(type==='pagestale')local.at(-1).isConnected=false;
    await choices[1].onclick(event);
    if(type==='pagestale'){assert.equal(calls.length,beforeLookup);return}
    assert.equal(calls.at(-1).body.ed2k,local.at(-1).getAttribute());
    assert.equal(calls.at(-1).body.src,'LTX');
    await choices[0].onclick(event);await choices[1].onclick(event);
    assert.equal(calls.length,beforeLookup+1);assert.equal(opened,0);
    console.log('PASS explicit page selection, no automatic submission or duplicates');return;
  }
  if(type.startsWith('copy')||type==='unavailable'){
    const web=active().find(x=>x.textContent==='改用网页获取');
    assert(web);await web.onclick({...event,isTrusted:false});assert.equal(opened,0);
    await web.onclick(event);assert.equal(opened,1);assert.equal(closed,type==='unavailable'?0:1);
  }
  assert.equal(unsafeClicks,0);
  assert(!data['lookup:'+id]);assert.equal(launched,'');
  if(type==='changed'){
    assert.equal(calls.length,beforeLookup);assert.equal(active().length,0);
    console.log('PASS stale lookup discarded if tag removed');return;
  }
  if(type==='copyfallbacked'){assert(prevented);assert.equal(copyListener,null)}
  if(type==='ed'||type==='copyed'||type==='copyfallbacked'){
    assert.match(ltx.textContent,/ED2K/);
    const button=active()[1];
    assert.match(button.textContent,/迅雷/);assert.equal(button.title,code+'-LTX.mp4');
    assert.equal(button.tag,'a');
    assert.throws(()=>new URL(ed),{code:'ERR_INVALID_URL'});
    const ready=new URL(button.href);
    assert.equal(ready.protocol,'thunder:');
    assert.equal(Buffer.from(ready.href.slice('thunder://'.length),'base64').toString(),'AA'+ed+'ZZ');
    let blocked=0;
    const guard={...event,preventDefault(){blocked++}};
    button.onclick({...guard,isTrusted:false});assert.equal(blocked,1);
    button.onclick(guard);assert.equal(blocked,1); // inspect handler only, no navigation in the VM
    assert.equal(prompts.length,0);
    await active()[2].onclick(event);
    const remote=active()[0];assert.match(remote.textContent,/发送到虚拟机迅雷/);
    await remote.onclick(event);assert.equal(calls.at(-1).body.ed2k,ed);
    assert(calls.at(-1).path.endsWith('/add'));assert.equal(calls.at(-1).body.code,code);assert.equal(calls.at(-1).body.src,'LTX');
    assert.equal(prompts[0][1],ed);
    marked=false;watch();button.onclick(guard);
    assert.equal(blocked,2);assert(!button.isConnected);
    assert.equal(launched,'');assert.equal(calls.length,beforeLookup+1);
    console.log('PASS SONE-892: native thunder URL roundtrip, stale/synthetic click guard, copy fallback, no launch',type);return;
  }
  if(type==='503')assert.match(ltx.textContent,/有版本.*503/);
  if(type==='blocked')assert(ltx.textContent.includes('访问受限'));
  if(type==='404'||type==='missing')assert(ltx.textContent.includes('没有对应资源'));
  if(type==='timeout')assert(ltx.textContent.includes('超时'));
  if(type==='unavailable')assert.match(ltx.textContent,/无法打开/);
  if(type==='wrong'||type==='copywrong')assert.match(ltx.textContent,/核对/);
  const useLtx=['hit','copyauto','different'].includes(type);
  if(useLtx){
    assert.match(ltx.textContent,/LTXLib.*磁力/);
    assert.equal(active().length,1);
  }else{
    assert(active().length>=1); // retry or manual web fallback
    assert(items.every(i=>i.button));
    const btn=items[1].button;
    sync();
    assert.equal(btn,items[1].button);
    await btn.onclick(event);
  }
  assert.equal(calls.length,2);
  assert(calls[1].path.endsWith('/add'));
  assert.equal(calls[1].body.src,useLtx?'LTX':'JavDB');
  assert(calls[1].body.magnet.includes((useLtx?'c':'b').repeat(40)));
  console.log('PASS on-demand LTXLib, selected row:',type);
}

async function probe(caseName,code='SONE-892'){
  const menus={},messages=[],gets=[];
  let executed=false;
  const uri='ed2k://|file|'+encodeURIComponent(code+'.mp4 LTX')+'|654321|'+'b'.repeat(32)+'|/';
  const json=JSON.stringify({link:caseName==='wrong'?uri.replace(code,code+'0'):uri});
  const body=caseName==='label'?'ED2K':
    caseName==='truncated'?uri.slice(0,-7):
    caseName==='suffix'?json.replace('.mp4','.exe'):
    caseName==='encoded'?JSON.stringify(encodeURIComponent(uri)):
    caseName==='escaped'?json.replaceAll('/','\\/').replaceAll('|','\\u007c'):
    caseName==='challenge'?'<script>challenge</script>':caseName==='empty'?'':caseName==='real200'?'<title>Just a moment...</title>'+json:
    caseName==='keyword'?JSON.stringify({challenge:false,link:uri}):json;
  const root={textContent:'',querySelector:()=>null,querySelectorAll:q=>q.startsWith('script,')?
    [{tagName:'SCRIPT',textContent:body,remove(){}}]:[]};
  const ctx={location:{hostname:'javdb.com'},URL,GM_registerMenuCommand:(k,f)=>menus[k]=f,
    GM_xmlhttpRequest:r=>{
      gets.push(r);
      r.onload({status:caseName==='challenge'?403:200,responseHeaders:caseName==='header'?'cf-mitigated: challenge':'',finalUrl:r.url,responseText:body});
    },document:{querySelector:()=>null,createElement:t=>{assert.equal(t,'template');return {content:root}}},
    prompt:()=>code,alert:s=>messages.push(s),GM_openInTab(){executed=true}};
  await vm.runInNewContext(source,ctx);
  await menus['只读测试 LTXLib 直连']();
  assert.equal(gets.length,1);assert.equal(messages.length,1);
  const r=gets[0];
  assert.equal(r.method,'GET');assert.equal(r.url,'https://ltxlib.dpdns.org/movie/'+code);
  assert.equal(r.anonymous,false);assert.equal(r.redirect,'error');
  assert(!r.headers&&!r.cookie&&!r.data&&!executed);
  assert(!messages[0].includes('ed2k://')&&!messages[0].includes('thunder://'));
  if(caseName==='challenge')assert.match(messages[0],/验证页.*403/);
  else if(caseName==='real200'||caseName==='header')assert.match(messages[0],/验证页.*200/);
  else if(caseName==='label')assert.match(messages[0],/未检测到地址.*未提交任务/);
  else if(caseName==='truncated')assert.match(messages[0],/地址不完整.*未提交任务/);
  else if(caseName==='suffix')assert.match(messages[0],/文件扩展名.*未提交任务/);
  else if(caseName==='wrong')assert.match(messages[0],/番号不符.*未提交任务/);
  else if(caseName==='empty')assert(!messages[0].includes('已核对 ED2K'));
  else assert(messages[0].includes(code+'-LTX.mp4'),messages[0]);
  console.log('PASS mock read-only session probe',code,caseName);
}

function testLinkHelpers(){
  const start=source.indexOf('function ed2k('), end=source.indexOf('if(location.hostname===',start);
  assert(start>=0&&end>start);
  let handler,blocked=0;
  const nav={},doc={
    addEventListener(kind,fn,capture){assert.equal(kind,'copy');assert(capture);assert(!handler);handler=fn},
    removeEventListener(kind,fn,capture){assert.equal(kind,'copy');assert(capture);assert.equal(handler,fn);handler=null}
  };
  const {ed2k,codeMatch,buttonMagnet,namedMagnet}=vm.runInNewContext(
    source.slice(start,end)+';({ed2k,codeMatch,buttonMagnet,namedMagnet})',
    {URL,document:doc,unsafeWindow:{navigator:nav}});
  const match=codeMatch('SONE-892'),uri=name=>'ed2k://|file|'+name+'|9876543210|'+'a'.repeat(32)+'|/';
  const video='样例+空 格 100% SONE-892';
  const input=uri(encodeURIComponent(video+'.mp4 LTX'));
  const expected=uri(encodeURIComponent(video+'-LTX.mp4'));
  for(const raw of [input,encodeURIComponent(input),'ed2k://'+encodeURIComponent(input.slice(7)),expected]){
    assert.equal(ed2k(raw,match),expected);
  }
  assert.equal(ed2k(uri('SONE-892.MP4 lTx'),match),uri('SONE-892-LTX.MP4'));
  assert.equal(ed2k(uri('SONE-892-LTX.mkv%20LTX'),match),uri('SONE-892-LTX.mkv'));
  assert.equal(ed2k(uri('SONE-892.webm'),match),uri('SONE-892.webm'));
  for(const name of ['SONE-8920.mp4 LTX','XSONE-892.mp4','SONE-892.mp4 LTX.exe',
    'SONE-892.mp4 LTX1','SONE-892.exe LTX','SONE-892%2Fbad.mp4','SONE-892%5Cbad.mp4',
    'SONE-892%252Fbad.mp4','SONE-892%0D.mp4','SONE-892%7C.mp4','SONE-892%ZZ.mp4',
    'SONE-892.mp4%20LTX%00','SONE-892.mp4%2520LTX']){
    assert.equal(ed2k(uri(name),match),undefined,name);
  }
  for(const raw of [input.replace('9876543210','0'),input.replace('aaaa','zzzz'),input+'more',null]){
    assert.equal(ed2k(raw,match),undefined);
  }
  assert.equal(namedMagnet(row('SONE-8920','d').href,match,'SONE-892'),undefined);
  const textarea={click(){
    doc.activeElement={tagName:'TEXTAREA',value:input};
    handler({preventDefault(){blocked++}});
  }};
  assert.equal(buttonMagnet(textarea,match),expected);
  nav.clipboard=Object.freeze({writeText(){throw Error('read only')}});
  assert.equal(buttonMagnet(textarea,match),expected);
  assert.equal(blocked,2);assert.equal(handler,null);
  const writes=[],prototype={writeText(x){writes.push(x)}};
  for(const clip of [Object.create(prototype),{...prototype}]){
    nav.clipboard=clip;
    const desc=Object.getOwnPropertyDescriptor(clip,'writeText');
    assert.equal(buttonMagnet({click(){clip.writeText(input)}},match),expected);
    assert.equal(buttonMagnet({click(){clip.writeText('other text')}},match),undefined);
    assert.throws(()=>buttonMagnet({click(){throw Error('fixture')}},match),/fixture/);
    assert.deepEqual(Object.getOwnPropertyDescriptor(clip,'writeText'),desc);
    assert.equal(handler,null);
  }
  assert.deepEqual(writes,['other text','other text']);
  console.log('PASS ED2K name, encoding, unsafe suffixes, number boundaries and clipboard restoration');
}

(async()=>{
  testLinkHelpers();
  for(const kind of ['json','escaped','encoded','empty','wrong','challenge'])await probe(kind);
  for(const name of ['label','truncated','suffix','wrong'])await probe(name,'SNOS-334');
  await probe('escaped','HMN-707');for(const k of ['keyword','real200','header'])await probe(k,'HMN-707');
  for(const k of ['under','page','pageempty','pagestale','wish','wishOnly','wishAndTag','absent','late','changed','503','ed','copyed','copyfallbacked','hit','missing','different','404','blocked','wrong','timeout','unavailable','copyauto','copywrong','existing'])await run(k);
})();

async function testSubmissionStatus(){
  const h='a'.repeat(40),code='LAB-802';
  const pending={h,thunder:1,online:true,phase:'waiting',detail:'迅雷下载中',pct:11};
  const steps=[pending,{...pending,online:false},{...pending,detail:'错误：迅雷报告 ED2K 下载失败'}];
  const labels=[];
  const button={isConnected:true,set textContent(s){labels.push(s)}};
  const run=vm.runInNewContext(source.slice(source.indexOf('async function trackSubmission'),source.indexOf('async function send(event'))+';trackSubmission',{
    pageCode:()=>code,code,setTimeout:fn=>fn(),api:async(path,p)=>{
      assert.equal(path,'/tasks');assert.equal(p.h,h);return [{h:'wrong',phase:'done'},steps.shift()];
    }
  });
  await run(button,h);
  assert.match(labels[0],/11%/);
  assert.match(labels[1],/离线/);
  assert.match(labels[2],/ED2K/);
  assert.equal(labels.length,3);
  console.log('PASS submission progress, offline and ED2K failure feedback');
}
testSubmissionStatus().catch(e=>{console.error(e);process.exitCode=1});
