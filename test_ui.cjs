const vm=require('node:vm'),assert=require('node:assert/strict');
const source=require('node:fs').readFileSync('nas.user.js','utf8');
const id='7'.repeat(36);
const row=(name,hash)=>({dataset:{},href:'magnet:?xt=urn:btih:'+hash.repeat(40)+'&dn='+name,innerText:name,closest:()=>null});
async function run(type,ene){
  const fc=type.startsWith('fcrow'),jq=type.startsWith('jqrow');
  const sample=type==='padded'?['CWPBD-99','CWPBD-099-C-4K.60帧.mp4']:
    type==='iso'?['MKBD-S77','av4ch.com@MKBD-S77.iso']:null;
  const negative=type==='compact'||!!sample||fc||type.startsWith('submit')||['under','wish','wishOnly','absent','late'].includes(type);
  const code=type==='compact'?'RED-056':ene?ene:type==='mismatch'?'LEGSJAPAN-1147':sample?sample[0]:fc?'FC2-4901244':jq?'JQJ-016':type==='under'?'043026-100':type.startsWith('page')?'TEST-334':negative?'SONE-890':type==='missing'||type==='different'?'YMDD-504':'SONE-892';
  // Public JavDB metadata: bK9m1d has a category; mOyWN5 only has a request button with a counter.
  const marker={textContent:'LTX破解',getAttribute:()=>'/tags?c7=390'};
  let marked=!negative,watch;
  const panel={querySelectorAll(q){
    if(q==='.review-buttons a,.review-buttons button')return type.startsWith('wish')?
      [{textContent:type==='wishOnly'?'想看破解版':'想看破解版\n  2'}]:[{textContent:'想看'}];
    assert(q.includes('.panel-block .value a[href*="/tags?"]')&&q.includes('.panel-block .ranking-tags '));
    return marked?[marker]:[{textContent:'求LTX破解榜',getAttribute:()=>'/tags?c7=39'}];
  }};
  const data={url:'http://localhost:8765',token:'x'.repeat(32)};
  const calls=[],prompts=[],alerts=[],items=[row(code+'-HD','a'),row('B','b')];
  if(type==='compact'){
    const names=['Red Hot RED056 - Kokoro Wakaba','RED056-AVI','site@RED056-AVI.torrent',
      'Tokyo-hot-red056.torrent','RED056(DVD).torrent','RED056(DVD).torrent'];
    items.splice(0,items.length,...names.map((n,i)=>row(n,'abcdef'[i])));
  }
  const hashes=[];
  let switchHash='1'.repeat(40),switchReads=0;
  if(type==='switchlinkBase32'){
    items[0].href=items[0].href.replace('a'.repeat(40),'CEIRCEIRCEIRCEIRCEIRCEIRCEIRCEIR');
  }
  if(type==='switchlinkEd'){
    switchHash=require('node:crypto').createHash('sha256').update('ed2k:'+'a'.repeat(32)+':19575436860').digest('hex').slice(0,40);
    const raw='ed2k://|file|'+code+'.mp4|19575436860|'+'A'.repeat(32)+'|h='+'Z7'.repeat(16)+'|/';
    items[0].href=raw;
    items.push({...row(code,'a'),href:raw.replace('.mp4','-renamed.mp4')});
    items.push({...row(code,'a'),href:raw.replace('19575436860','19575436861')});
  }
  if(type==='mismatch'){
    items[0]=row('legsjapan-1147.mp4','a');
    items[1]=row('HarukaSuzuno-504.mp4','b');
    items[1].href=items[1].href.split('&')[0];
  }
  if(sample)items[0]={...row(sample[1],'a'),href:'ed2k://|file|'+encodeURIComponent(sample[1])+'|22222222222|'+'a'.repeat(32)+'|/'};
  if(jq){
    items.push(row('[javdb.com]JQJ-016-LTX-无水印','d'));
    items[2].innerText='JQJ-016-LTX-无水印 高清 4.80GB';
    if(type==='jqrowmultiple'||type==='jqrowcancel')items.push(row(code+'-LTX-4K','c'));
    if(type==='jqrowduplicate')items.push(row(code+'-LTX','D'));
    if(type==='jqrowhidden'){
      items[2].getClientRects=()=>[];
      items[2].innerText='';
      items[2].querySelector=q=>({textContent:q==='.name'?'JQJ-016-LTX-无水印':'4.80GB'});
    }
  }
  if(fc){
    for(const [i,name] of ['avfan08.com@FC2PPV-4901244_iris2.mp4','FC2PPV-4901244_SP_iris2.mp4',
          'av4ch.com@fc2-4901244.mp4','avfan08.com@fc2-4901244_SP.mp4','fc2-49012440.mp4'].entries()){
      const raw='ed2k://|file|'+name+'|123456|'+String(i).repeat(32)+'|/';
      items.push({...row(name,'c'),href:'',raw,getAttribute(){return this.raw}});
    }
  }
  let direct=0;
  let bar,sync,opened=0,closed=0,launched='',reads=0;
  const remote=ene?'550'+ene:code;
  const ed='ed2k://|file|'+remote+(ene?'.mp4|'+(ene==='ENE-015'?6093113884:2177030789)+'|':'-LTX.mp4|123456|')+ '1'.repeat(32)+'|/';
  const rawEd=ene==='ENE-015'?ed.replace('|/','|h='+'A2'.repeat(16)+'|/'):ene?ed:ed.replace('-LTX.mp4','.mp4%20LTX');
  const choice=(uri,label=code+'-LTX.mp4')=>({isConnected:true,innerText:label,getAttribute:()=>uri,getClientRects:()=>[{}]});
  const local=[choice(ed),choice(ed),choice(ed.replace(code,code+'0')),choice(ed.replace('-LTX','')),
    choice(ed,code+'0-LTX'),choice(ed.replace('-LTX','-LTX-4K').replace('1'.repeat(32),'2'.repeat(32)))];
  let copyListener,prevented=false,unsafeClicks=0;
  for(const item of items)item.after=b=>item.button=b;
  const late=['jqrowlate','jqrowpending','jqrowafter'].includes(type)?items.pop():null;
  const el=tag=>({tag,style:{},click(){launched=this.href},contains:()=>false,setAttribute(){},children:[],append(...a){this.children.push(...a)},prepend(...a){this.children.unshift(...a)},remove(){this.isConnected=false},isConnected:true});
  const event={isTrusted:true,preventDefault(){},stopPropagation(){}};
  const write=()=>{throw Error('unexpected clipboard write')};
  const clipboard={writeText:write};
  const ctx={URL,TextEncoder,btoa,MutationObserver:class{constructor(f){this.f=f}observe(node){if(node===panel)watch=this.f;else sync=this.f}disconnect(){}},unsafeWindow:{navigator:type==='copyfallbacked'?{}:{clipboard}},crypto:{randomUUID:()=>id},setTimeout:f=>setImmediate(f),clearTimeout:clearImmediate,
    GM_getValue:k=>data[k],GM_setValue:(k,v)=>data[k]=v,GM_deleteValue:k=>delete data[k],
    GM_registerMenuCommand(){},GM_xmlhttpRequest:r=>{
      if(r.method==='GET'){
        direct++;
        assert.equal(r.url,'https://ltxlib.dpdns.org/movie/'+remote);
        assert(!r.headers?.Authorization&&!r.data);
        assert.equal(r.redirect,'error');
        // Marker removal starts a status GET while the old click is still checking for an open tab.
        if(negative||type==='changed'&&direct===1)return r.onload({status:404,finalUrl:r.url,responseText:''});
        if(type==='timeout')return r.ontimeout();
        if(type==='jqrowpending'){items.push(late);sync()}
        const status=type==='503'?503:type==='blocked'?403:type==='404'?404:200;
        return r.onload({status,finalUrl:r.url,responseText:type.startsWith('page')?'ED2K':'mock'});
      }
      assert.equal(r.redirect,'error');
      assert.equal(r.anonymous,true);
      assert.equal(r.headers.Authorization,'Bearer '+data.token);
      if(r.url.endsWith('/tasks')){
        const query=JSON.parse(r.data);
        if(type.startsWith('switchlink')){
          const task={code,h:switchHash,phase:'waiting',replaceTid:'123',src:'JavDB',error:'stalled',sizeBytes:19575436860,sizeKind:'exact',received:462493107};
          if(!switchReads++&&['switchlinkQueued','switchlinkRace','switchlinkComplete'].includes(type)){
            Object.assign(task,{phase:'queued',replaceTid:'',error:'',thunder:true,received:0,sizeBytes:1000,sizeKind:'page'});
          }else if(type==='switchlinkComplete')task.pct=100;
          if(type==='switchlinkBlocked')task.canSwitch=false;
          return r.onload({status:200,responseText:JSON.stringify([task])});
        }
        assert(query.code===code||query.h==='existing');
        return r.onload({status:200,responseText:'[]'});
      }
      calls.push({path:r.url,body:JSON.parse(r.data)});
      if(type==='switchlinkBusy'&&r.url.endsWith('/add')&&[1].includes(calls.filter(c=>c.path.endsWith('/add')).length))
        return r.onload({status:400,responseText:JSON.stringify({error:'正在处理文件，请稍后重试'})});
      if(type==='switchlinkTimeout'&&r.url.endsWith('/add'))return r.ontimeout();
      if(type.startsWith('switchlink')&&r.url.endsWith('/add'))return r.onload({status:200,responseText:JSON.stringify({phase:'queued'})});
      if(r.url.endsWith('/add')&&calls.length===2){
        if(type==='submitabort')return r.onabort();
        if(type==='submittimeout')return r.ontimeout();
        if(type==='submitdenied')return r.onload({status:401,responseText:'Unauthorized'});
        if(type==='submitfailed')return r.onload({status:200,responseText:'{"h":"existing","phase":"waiting","error":"fixture"}'});
        if(type.startsWith('submitconflict'))return r.onload({status:200,responseText:'{"conflict":true,"hits":[]}'});
      }
      let value=r.url.endsWith('/status')?{count:type==='hit'?0:1,versions:[type==='existing'?'LTX':'普通版'],ltx:type==='existing'}:{phase:'queued'};
      r.onload({status:200,responseText:JSON.stringify(value)})
    },
    location:{hostname:'javdb.com',origin:'https://javdb.com',pathname:'/v/AbC12',search:'?private=1'},alert:s=>alerts.push(s),prompt:(q,v)=>{
      prompts.push([q,v]);
      if(type==='submitconflictrow')items[0].href=items[1].href;
      if(type==='submitconflictpath')ctx.location.pathname='/v/other';
      if(type==='submitconflictserver')data.url='http://localhost:8766';
      if(type==='submitconflicttoken')data.token='z'.repeat(32);
      return type==='jqrowcancel'?null:type.startsWith('submitconflict')?'1':'2';
    },
    document:{getElementById:()=>null,querySelector:q=>q.includes('first-block')?{innerText:type==='compact'?'RED056':type==='under'?'043026_100':code,closest:q=>q==='.video-meta-panel'?panel:null,after(b){bar=b}}:null,
      querySelectorAll:q=>{reads++;if(q.includes('magnet:'))return items;if(q.includes('ed2k:'))return type==='pageempty'?[]:local;assert.fail(q)},createElement:tag=>tag==='template'?{content:{
        textContent:type==='missing'?'未找到与「'+code+'」匹配的作品':'',
        querySelectorAll:q=>q.includes('ed2k')?(type==='ed'?[{dataset:{ed2k:rawEd}}]:[]):
          q.includes('magnet:')&&jq&&!['jqrowafter','jqrowpending'].includes(type)?
          [row(code+'-LTX','e'),...(['jqrowmultiple','jqrowcancel'].includes(type)?[row(code+'-LTX-4K','f')]:[])]:
          q.includes('magnet:')&&['hit','wrong','different','changed'].includes(type)?[row(type==='wrong'?code+'0':code,'c')]:[]
      }}:el(tag)}};
  ctx.GM_openInTab=(url,opts)=>{
    opened++;assert.equal(url,'https://ltxlib.dpdns.org/movie/'+remote+'#bridge='+id);assert.equal(opts.active,false);
    if(type==='unavailable')throw Error('cannot open tab');
    if(type!=='timeout')vm.runInNewContext(source,{...ctx,location:{hostname:'ltxlib.dpdns.org',pathname:'/movie/'+remote,hash:'#bridge='+id},
      document:{addEventListener(kind,f){copyListener=f},removeEventListener(){copyListener=null},
        activeElement:{tagName:'TEXTAREA',value:rawEd},body:{innerText:type==='503'?'Error 503 Backend.max_conn reached':type==='missing'?'x'.repeat(400)+'未找到与「'+code+'」匹配的作品':type==='different'?'未找到与「YMDD-5040」匹配的作品':''},title:type==='blocked'?'403 Forbidden':type==='404'?'404 NOT FOUND':remote,querySelector:()=>({querySelectorAll:q=>q.includes('ed2k')?(type==='ed'?[{dataset:{ed2k:encodeURIComponent(rawEd)}}]:[]):q.includes('copy-btn')?type.startsWith('copy')?[
        {title:code+'.mp4 LTX',innerText:'复制 ED2K 并打开迅雷',click(){unsafeClicks++}},
        {title:code+'0.mp4 LTX',innerText:'复制 ED2K',click(){unsafeClicks++}},
        {title:type==='copygeneric'?'':type==='copyed'?remote+'-LTX.mp4':code+'-LTX',innerText:type==='copyed'?'复制':type.endsWith('ed')?'复制 ED2K':'复制 磁力',
        click:()=>type==='copyfallbacked'?copyListener({preventDefault(){prevented=true}}):clipboard.writeText(type==='copyed'?rawEd:row(type==='copywrong'?code+'0':code,'c').href)}]:[]:q==='h1,h2'||type==='ed'||type.startsWith('copy')?[]:[row(type==='wrong'?code+'0':code,'c')]})}});
    return {close(){closed++}};
  };
  if(type==='switchlinkEd')ctx.crypto.subtle={digest(...args){
    const promise=require('node:crypto').webcrypto.subtle.digest(...args);
    hashes.push(promise);return promise;
  }};
  await vm.runInNewContext(source,ctx);
  if(type.startsWith('switchlink')){
    const change=bar.children[2].children.find(x=>x.textContent==='换链接');
    if(type==='switchlinkBlocked'){assert(!change);return}
    assert(change);let comparison;ctx.confirm=message=>{comparison=message;return true};
    if(type==='switchlinkQueued'||type==='switchlinkComplete'){
      await new Promise(r=>setImmediate(r));
      assert.equal(switchReads,2);
      if(type==='switchlinkComplete'){assert(!change.isConnected);return}
    }
    change.onclick(event);
    await new Promise(r=>setImmediate(r));
    if(type==='switchlinkEd'){
      await Promise.all(hashes);
      await new Promise(r=>setImmediate(r));
      assert.equal(hashes.length,2,'same ED2K hash + size checked once despite renamed file');
      assert(items[2].button.disabled);
      assert(!items[3].button.disabled);
    }
    if(type==='switchlinkEd'||type==='switchlinkBase32'){
      assert(items[0].button.disabled);
      assert.match(items[0].button.textContent,/当前链接/);
      await items[0].button.onclick(event);
      assert(!calls.some(c=>c.path.endsWith('/add')));
    }
    assert(items[1].button,'alternate link control');
    await items[1].button.onclick(event);
    const a=calls.filter(c=>c.path.endsWith('/add'));
    if(type==='switchlinkTimeout'){assert.equal(a.length,1);return}
    if(type==='switchlinkBusy'){
      assert.deepStrictEqual(a.map(x=>!!x.body.checking),[false,false]);
      assert(a.every(x=>x.body.replaceTid==='123'&&x.body.replace==='1'.repeat(40)));
      return;
    }
    assert.equal(a.length,1,JSON.stringify(alerts));
    assert(comparison.includes('删除旧迅雷任务'));
    assert(comparison.includes('原资源 总大小 18.231 GiB')&&comparison.includes('新资源 总大小'));
    assert(!comparison.includes('441.07'));
    assert.equal(a[0].body.replace,switchHash);
    assert.equal(a[0].body.replaceTid,'123');
    assert.equal(a[0].body.discardOld,true);
    assert.equal(a[0].body.origin,'https://javdb.com/v/AbC12');
    return;
  }
  assert.equal(clipboard.writeText,write);
  assert.equal(calls.length,1);
  assert(calls[0].path.endsWith('/status'));
  const [library,ltx,actions]=bar.children;
  assert(library.textContent.includes(type==='hit'?'未入库':type==='existing'?'LTX':'普通版'));
  const active=()=>actions.children.filter(x=>x.isConnected);
  const refresh=bar.children[3];
  assert.equal(direct,Number(negative));assert.equal(opened,0,'never open an LTX tab on page load');
  assert.equal(launched,'');
  if(type==='mismatch'){
    assert.match(items[1].button.textContent,/番号不符/);
    let warned=0;
    ctx.confirm=message=>{assert.match(message,/HarukaSuzuno-504/);warned++;return false};
    await items[1].button.onclick(event);
    assert.equal(warned,1);
    assert.equal(calls.length,1);
    await items[0].button.onclick(event);
    assert.equal(warned,1);
    assert.equal(calls[1].body.magnet,'magnet:?xt=urn:btih:'+'a'.repeat(40));
    return;
  }
  if(type==='compact'){
    assert.equal(items.length,6);
    assert(items.every(i=>i.button));
    assert.equal(calls[0].body.code,'RED-056');
    await items[0].button.onclick(event);
    const added=calls.filter(c=>c.path.endsWith('/add'));
    assert.equal(added.length,1);
    assert.equal(added[0].body.code,'RED-056');
    assert.equal(added[0].body.src,'JavDB');
    console.log('PASS compact page RED056, six magnets, canonical status and payload');
    return;
  }
  if(sample){
    assert(items[1].button);
    const b=items[0].button;
    assert.match(b.title,/普通版/);
    await b.onclick(event);
    assert.equal(calls[1].body.src,'JavDB');
    assert.equal(calls[1].body.code,code);
    assert.equal(calls[1].body.ed2k,items[0].href);
    console.log('PASS first ED2K row',code);
    return;
  }
  if(fc){
    for(const item of items.slice(2,6))assert.match(item.button.textContent,/虚拟机迅雷/);
    assert(!items[6].button);
    const selected=items[Number(type.at(-1))+2],btn=selected.button;
    if(type.includes('stale'))selected.raw=items[3].raw;
    await btn.onclick(event);
    if(type.includes('stale')){assert.equal(calls.length,1);return}
    assert.equal(calls.length,2);
    assert.equal(calls[1].body.ed2k,selected.raw.replace('@','%40'));
    assert.equal(calls[1].body.src,'JavDB');assert(!calls[1].body.magnet);
    assert.equal(direct,1);assert.equal(opened,0);
    console.log('PASS FC2 JavDB ED2K row routes to virtual Thunder as ordinary version',type);
    return;
  }
  if(jq){
    const quick=active()[0];
    assert.equal(active().length,1);
    assert.match(quick.textContent,/自动发送 LTX 到虚拟机迅雷/);
    if(type==='jqrowlate')items.push(late);
    else if(late){
      await quick.onclick(event);
      assert.equal(direct,1);assert.equal(calls.length,1);
      if(type==='jqrowafter'){items.push(late);sync()}
      assert.match(ltx.textContent,/HTTP 200.*未包含/);
      assert.match(items[2].button.textContent,/LTX/);
      await quick.onclick(event);
      assert.equal(direct,2);assert.equal(calls.length,1);
      return;
    }
    if(type==='jqrowstale'){
      items[2].href=items[0].href;
      const stale=items[2].button;
      await stale.onclick(event);sync();
      assert(stale.disabled);assert.equal(calls.length,1);assert.equal(direct,0);return;
    }
    const plain=type==='jqrowplain',inline=type==='jqrowinline';
    await (plain?items[0].button:inline?items[2].button:quick).onclick(event);
    if(type==='jqrowcancel'){assert.equal(calls.length,1);assert(!quick.disabled);return}
    assert.equal(calls.length,2);
    assert.equal(prompts.length,type==='jqrowmultiple'?1:0);
    assert.equal(calls[1].body.src,plain?'JavDB':'LTX');
    const hash=plain?'a':inline?'d':type==='jqrowmultiple'?'f':'e';
    assert.equal(calls[1].body.magnet,'magnet:?xt=urn:btih:'+hash.repeat(40));
    if(inline)assert.equal(calls[1].body.sizeBytes,Math.ceil(4.8*1024**3));
    assert.equal(direct,plain||inline?0:1);assert.equal(opened,0);
    console.log('PASS JavDB local LTX and ordinary magnets stay separate',type);
    return;
  }
  if(type.startsWith('submit')){
    const btn=items[0].button;
    await btn.onclick(event);
    assert.equal(calls[1].body.magnet,'magnet:?xt=urn:btih:'+'a'.repeat(40));
    if(type==='submitfailed'){
      assert.match(btn.textContent,/任务失败/);
      assert.equal(btn.title,'fixture');assert.equal(btn.disabled,true);
      await btn.onclick(event);assert.equal(calls.length,2);
    }else if(type==='submitconflict'){
      assert.equal(calls.length,3);
      assert.equal(calls[2].body.mode,'version');
      assert.equal(calls[2].body.magnet,calls[1].body.magnet);
    }else if(type.startsWith('submitconflict')){
      assert.equal(prompts.length,1);
      assert.equal(calls.length,2,'no second submission after page, resource or NAS change');
      assert.match(alerts[0]||btn.textContent,/变更|变化/);
    }else{
      assert.equal(calls.length,2,'never auto-retry /add');
      assert.equal(btn.disabled,false);
      assert.match(alerts[0],type==='submitabort'?/中断/:type==='submittimeout'?/超时/:/未授权/);
      await btn.onclick(event);
      assert.equal(calls.length,3);assert.equal(btn.disabled,true);
      assert.match(btn.textContent,/已接收/);
    }
    console.log('PASS guarded submission',type);return;
  }
  if(type==='under'){
    assert.equal(calls[0].body.code,'043026-100');
    items[0].innerText='043026_100 1.86GB, 16 files';
    sync();
    await items[0].button.onclick(event);
    assert.equal(calls.at(-1).body.code,'043026-100');
    assert.equal(calls.at(-1).body.sizeBytes,Math.ceil(1.86*1024**3));
    return;
  }
  if(negative){
    assert.equal(active().length,0);assert(items[0].button.isConnected);
    assert(!ltx.textContent.includes('有版本'));
    assert.equal(ltx.textContent,'LTX：无破解版');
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
    assert.equal(direct,2);assert.equal(opened,0);assert(calls.every(x=>x.path.endsWith('/status')));
    if(type==='wish'){
      assert.equal(ltx.textContent,'LTX：无破解版');assert(items[1].button.isConnected);
      await items[1].button.onclick(event);
      assert.equal(calls.at(-1).body.src,'JavDB');assert.equal(opened,0);
    }
    console.log('PASS unmarked: one LTX GET on load and explicit recheck, no tab:',type);return;
  }
  assert.match(ltx.textContent,/有版本/);assert.equal(reads,type==='existing'?0:1);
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
  assert.equal(direct,type==='changed'?2:1);assert.equal(opened,0);assert.equal(closed,0);
  if(type.startsWith('page')){
    assert.equal(calls.length,beforeLookup);
    assert(active().some(b=>b.textContent==='改用网页获取'));
    assert(!active().some(b=>b.textContent.startsWith('发送到虚拟机迅雷')));
    assert.match(ltx.textContent,/LTXLib HTTP 200/);
    console.log('PASS no JavDB substitution when LTXLib has no address',type);return;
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
    assert.equal(active().length,1);
    assert.equal(calls.at(-1).body.ed2k,ed);
    if(ene)assert.equal(calls.at(-1).body.code,ene);
    assert.equal(calls.at(-1).body.src,'LTX');
    assert.equal(launched,'');assert.equal(prompts.length,0);
    assert.equal(calls.length,beforeLookup+1);
    console.log('PASS ED2K single NAS submission, no local launch',type);return;
  }
  if(type==='503')assert.match(ltx.textContent,/有版本.*503/);
  if(type==='blocked')assert(ltx.textContent.includes('访问受限'));
  if(type==='404'||type==='missing')assert(ltx.textContent.includes('没有对应资源'));
  if(type==='timeout')assert(ltx.textContent.includes('超时'));
  if(type==='unavailable')assert.match(ltx.textContent,/无法打开/);
  if(type==='wrong'||type==='copywrong')assert.match(ltx.textContent,/核对/);
  const useLtx=['hit','copyauto','copygeneric','different'].includes(type);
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
  assert.equal(calls[1].body.origin,'https://javdb.com/v/AbC12');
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
  const ctx={location:{hostname:'javdb.com'},URL,TextEncoder,GM_registerMenuCommand:(k,f)=>menus[k]=f,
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

async function testLinkHelpers(){
  const start=source.indexOf('function ed2k('), end=source.indexOf('if(location.hostname===',start);
  assert(start>=0&&end>start);
  let handler,blocked=0;
  const nav={},doc={
    addEventListener(kind,fn,capture){assert.equal(kind,'copy');assert(capture);assert(!handler);handler=fn},
    removeEventListener(kind,fn,capture){assert.equal(kind,'copy');assert(capture);assert.equal(handler,fn);handler=null}
  };
  const {ed2k,codeMatch,buttonMagnet,namedMagnet,addFile,inferAlias}=vm.runInNewContext(
    source.slice(start,end)+';({ed2k,codeMatch,buttonMagnet,namedMagnet,addFile,inferAlias})',
    {URL,TextEncoder,document:doc,unsafeWindow:{navigator:nav},setTimeout,clearTimeout});
  const match=codeMatch('SONE-892'),uri=name=>'ed2k://|file|'+name+'|9876543210|'+'a'.repeat(32)+'|/';
  const aliasRow=n=>({innerText:n+'.mp4',href:uri(n+'.mp4')});
  assert.equal(inferAlias('TEST-123',[aliasRow('789TEST-123')]).full,'789TEST-123');
  assert(!inferAlias('TEST-123',[aliasRow('789TEST-124')]));
  assert(!inferAlias('TEST-123',[aliasRow('789TEST-123'),aliasRow('780TEST-123')]));
  assert(!inferAlias('TEST-123',[{...aliasRow('789TEST-124'),innerText:'789TEST-123'}]));
  const compact='avfan09.com@snos00213hhb_60fps_restored.mp4 LTX';
  const snos=codeMatch('SNOS-213');
  assert.equal(ed2k(uri(encodeURIComponent(compact)),snos),uri(encodeURIComponent(compact.replace('.mp4 LTX','-LTX.mp4'))));
  assert(codeMatch('TEST-012').test('test00012hhb.mp4'));
  for(const bad of ['00214hhb','002130hhb','00213hhb2','00213other'])
    assert(!snos.test(compact.replace('00213hhb',bad)));
  const readCode=value=>vm.runInNewContext(source.slice(source.indexOf('function pageCode()'),source.indexOf('function rowSize('))+';pageCode()',
    {field:{innerText:value},path:'/v/item',location:{pathname:'/v/item'},onLtx:false});
  for(const value of ['RED056','red 056','ＲＥＤ０５６','RED_056'])assert.equal(readCode(value),'RED-056');
  assert.equal(readCode('ABC0123'),'ABC-0123');
  for(const value of ['FC2-PPV-1234567','043026-100','HDR10','RED056 DVD','RED0560X'])assert.equal(readCode(value),value);
  const jac=codeMatch('JAC-150');
  assert.equal(ed2k(uri('390JAC-150.ltx.mp4'),jac),uri('390JAC-150.ltx.mp4'));
  assert(namedMagnet('magnet:?xt=urn:btih:'+'a'.repeat(40)+'&dn=[javdb.com]390JAC-150.torrent',jac));
  for(const bad of ['391JAC-150','390JAC-151','1390JAC-150'])assert(!jac.test(bad));
  const base=uri('550ENE-015.mp4'),suffix='h='+'Z7'.repeat(16);
  const extended=base.replace('|/','|'+suffix+'|/');
  for(const raw of [extended,encodeURIComponent(extended),'ed2k://'+encodeURIComponent(extended.slice(7))]){
    assert.equal(ed2k(raw,codeMatch('550ENE-015')),base);
    assert.equal(ed2k(raw,codeMatch('ENE-015')),base);
    assert.equal(ed2k(raw,codeMatch('ENE-022')),undefined);
  }
  for(const bad of [suffix+'A',suffix.slice(0,-1),suffix.replace('Z','0'),suffix+'|'+suffix,'s=example.com']){
    assert.equal(ed2k(extended.replace(suffix,bad),codeMatch('ENE-015')),undefined);
  }
  const video='样例+空 格 100% SONE-892';
  const input=uri(encodeURIComponent(video+'.mp4 LTX'));
  const expected=uri(encodeURIComponent(video+'-LTX.mp4'));
  for(const raw of [input,encodeURIComponent(input),'ed2k://'+encodeURIComponent(input.slice(7)),expected]){
    assert.equal(ed2k(raw,match),expected);
  }
  assert.equal(ed2k(uri('SONE-892.MP4 lTx'),match),uri('SONE-892-LTX.MP4'));
  assert.equal(ed2k(uri('SONE-892-LTX.mkv%20LTX'),match),uri('SONE-892-LTX.mkv'));
  assert.equal(ed2k(uri('SONE-892.webm'),match),uri('SONE-892.webm'));
  assert.equal(ed2k(uri('SONE._892.webm'),match),uri('SONE._892.webm'));
  for(const code of ['FC2-1234567','FC2-PPV-1234567']){
    assert(ed2k(uri('FC2-PPV-1234567.mp4'),codeMatch(code)));
    assert(ed2k(uri('FC2_1234567.mp4'),codeMatch(code)));
    assert.equal(ed2k(uri('FC2-PPV-12345678.mp4'),codeMatch(code)),undefined);
  }
  const files=new Map();
  addFile(files,expected);
  addFile(files,uri('SONE-892-LTX.mp4').replace('a'.repeat(32),'A'.repeat(32)));
  assert.equal(files.size,1);
  assert.equal([...files.values()][0].uri,expected);
  addFile(files,expected.replace('9876543210','12345'));
  assert.equal(files.size,2);
  for(const name of ['.SONE-892.mp4','SONE-892-'+encodeURIComponent('字'.repeat(80))+'.mp4','SONE-8920.mp4 LTX','XSONE-892.mp4','SONE-892.mp4 LTX.exe',
    'SONE-892.mp4 LTX1','SONE-892.exe LTX','SONE-892%2Fbad.mp4','SONE-892%5Cbad.mp4',
    'SONE-892%252Fbad.mp4','SONE-892%0D.mp4','SONE-892%7C.mp4','SONE-892%ZZ.mp4',
    'SONE-892.mp4%20LTX%00','SONE-892.mp4%2520LTX']){
    assert.equal(ed2k(uri(name),match),undefined,name);
  }
  for(const raw of [input.replace('9876543210',String(120*2**30)),input.replace('9876543210','0'),input.replace('aaaa','zzzz'),input+'more',null]){
    assert.equal(ed2k(raw,match),undefined);
  }
  assert.equal(namedMagnet(row('SONE-8920','d').href,match,'SONE-892'),undefined);
  const link=row('SONE-892','d').href;
  assert.equal(namedMagnet(link+'&xt=urn:btih:'+'e'.repeat(40)),undefined);
  assert.equal(namedMagnet(link+'&xt=urn:btih:bad'),undefined);
  assert.equal(namedMagnet(link+'&dn=SONE-8920',match),undefined);
  assert.equal(namedMagnet(link.replace('urn:btih:','urn%3Abtih%3A')+'&xt=urn:btmh:1220'+'d'.repeat(64),match),
    'magnet:?xt=urn:btih:'+'d'.repeat(40));
  const textarea={click(){
    doc.activeElement={tagName:'TEXTAREA',value:input};
    handler({preventDefault(){blocked++}});
  }};
  assert.equal(await buttonMagnet(textarea,match),expected);
  nav.clipboard=Object.freeze({writeText(){throw Error('read only')}});
  assert.equal(await buttonMagnet(textarea,match),expected);
  assert.equal(blocked,2);assert.equal(handler,null);
  const writes=[],prototype={writeText(x){writes.push(x)}};
  for(const clip of [Object.create(prototype),{...prototype}]){
    nav.clipboard=clip;
    const desc=Object.getOwnPropertyDescriptor(clip,'writeText');
    assert.equal(await buttonMagnet({click(){clip.writeText(input)}},match),expected);
    assert.equal(await buttonMagnet({click(){clip.writeText('other text')}},match,2),undefined);
    await assert.rejects(()=>buttonMagnet({click(){throw Error('fixture')}},match),/fixture/);
    assert.deepEqual(Object.getOwnPropertyDescriptor(clip,'writeText'),desc);
    assert.equal(handler,null);
  }
  assert.deepEqual(writes,['other text','other text']);
  const clip=nav.clipboard={write(items){writes.push(items)},writeText:prototype.writeText};
  const before=Object.getOwnPropertyDescriptors(clip);
  const pending=(value,ms)=>({types:['text/plain'],async getType(t){
    assert.equal(t,'text/plain');
    return new Promise(r=>setTimeout(()=>r(new Blob([value],{type:t})),ms));
  }});
  let late;
  const copy=(text,ms=4)=>({title:'SONE-892',click(){
    late=clip.write([pending(text,ms)]);
    queueMicrotask(()=>clip.writeText('background text'));
  }});
  assert.equal(await buttonMagnet(copy(link),match),namedMagnet(link));
  assert.equal(await buttonMagnet(copy(row('SONE-8920','c').href),match),undefined);
  assert.equal(await buttonMagnet(copy(input),match),expected);
  assert.equal(await buttonMagnet(copy(input,30),match,3),undefined);
  assert.deepEqual(Object.getOwnPropertyDescriptors(clip),before);
  assert.equal(handler,null);
  await late;
  assert.deepEqual(writes.slice(2),Array(4).fill('background text'));
  const hashOnly='magnet:?xt=urn:btih:'+'8'.repeat(40);
  const delayed=value=>({title:'',click(){setTimeout(()=>clip.writeText(value),1)}});
  const asyncBlob={click(){setTimeout(()=>clip.write([pending(uri(compact),3)]),2)}};
  assert.equal(await buttonMagnet(asyncBlob,snos,150,'SNOS-213',true),uri(encodeURIComponent(compact.replace('.mp4 LTX','-LTX.mp4'))));
  assert.equal(await buttonMagnet(delayed(hashOnly),match,150,'SONE-892',true),hashOnly);
  assert.equal(await buttonMagnet(delayed(hashOnly+'&dn=SONE-8920.mp4'),match,150,'SONE-892',true),undefined);
  assert.equal(await buttonMagnet(delayed(hashOnly),match,35,'SONE-892',false),undefined);
  assert.equal(writes.at(-1),hashOnly);
  assert.deepEqual(Object.getOwnPropertyDescriptors(clip),before);
  console.log('PASS ED2K name, encoding, unsafe suffixes, number boundaries and clipboard restoration');
}

(async()=>{
  await testLinkHelpers();
  await testNasBoundary();
  await testSubmissionStatus();
  await run('switchlink');
  for(const type of ['Queued','Race','Complete','Base32','Ed','Blocked'])await run('switchlink'+type);
  await run('switchlinkBusy');
  await run('switchlinkTimeout');
  console.log('PASS link change: single request, explicit busy retry, no replay on timeout');
  for(const k of ['compact','mismatch','padded','iso','fcrow0','fcrow1','fcrow2','fcrow3','fcrowstale0','jqrow','jqrowplain','jqrowinline','jqrowstale','jqrowmultiple',
    'jqrowcancel','jqrowduplicate','jqrowhidden','jqrowlate','jqrowpending','jqrowafter'])await run(k);
  for(const k of ['abort','denied','failed','timeout','conflict','conflictrow','conflictpath','conflictserver','conflicttoken'])await run('submit'+k);
  for(const kind of ['json','escaped','encoded','empty','wrong','challenge'])await probe(kind);
  for(const name of ['label','truncated','suffix','wrong'])await probe(name,'SNOS-334');
  await probe('escaped','HMN-707');for(const k of ['keyword','real200','header'])await probe(k,'HMN-707');
  for(const ene of ['ENE-015','ENE-022'])for(const method of ['ed','copyed'])await run(method,ene);
  for(const k of ['under','page','pageempty','pagestale','wish','wishOnly','wishAndTag','absent','late','changed','503','ed','copyed','copyfallbacked','hit','missing','different','404','blocked','wrong','timeout','unavailable','copyauto','copygeneric','copywrong','existing'])await run(k);
})();

async function testSubmissionStatus(){
  const h='a'.repeat(40),code='LAB-802';
  const pending={h,thunder:1,online:true,phase:'waiting',detail:'迅雷下载中',pct:11};
  const steps=[pending,{...pending,online:false},{...pending,detail:'错误：迅雷报告 ED2K 下载失败'}];
  const labels=[],delays=[];
  const button={isConnected:true,set textContent(s){labels.push(s)}};
  const run=vm.runInNewContext(source.slice(source.indexOf('function phaseText('),source.indexOf('async function send(event'))+';trackSubmission',{
    pageCode:()=>code,code,setTimeout:(fn,ms)=>{delays.push(ms);fn()},api:async(path,p)=>{
      assert.equal(path,'/tasks');assert.equal(p.h,h);
      const t=steps.shift();
      if(t instanceof Error)throw t;
      if(t.detach)button.isConnected=false;
      return [{h:'wrong',phase:'done'},t];
    }
  });
  await run(button,h);
  assert.match(labels[0],/11%/);
  assert.match(labels[1],/离线/);
  assert.match(labels[2],/ED2K/);
  assert.equal(labels.length,3);
  delays.length=labels.length=0;
  steps.push(new Error('offline'),...Array(14).fill(pending),{h,phase:'indexing'},{h,phase:'cleanup'},{h,phase:'done'});
  await run(button,h);
  assert(delays.reduce((x,y)=>x+y)>60000);
  assert.match(labels[0],/恢复/);
  assert.match(labels.at(-3),/Emby/);
  assert.match(labels.at(-2),/清理/);
  assert.match(labels.at(-1),/处理完成/);
  steps.push({h,phase:'cancelled',detail:'错误：过期'});
  await run(button,h);
  assert.match(labels.at(-1),/已取消/);
  labels.length=0;
  steps.push(...Array(3).fill(new Error('offline')));
  await run(button,h);
  assert.equal(labels.length,3);assert.match(labels.at(-1),/面板/);
  labels.length=0;
  steps.push({...pending,detach:true});
  await run(button,h);
  assert.equal(labels.length,0);
  console.log('PASS submission progress, transient errors, offline, ED2K failures and stale responses');
}

async function testNasBoundary(){
  const data={token:'x'.repeat(32)},calls=[],menus={},alerts=[];
  const ctx={location:{hostname:'javdb.com'},URL,TextEncoder,GM_registerMenuCommand:(k,f)=>menus[k]=f,
    GM_getValue:k=>data[k],document:{querySelector:()=>null},prompt:()=>'21',alert:s=>alerts.push(s),
    GM_xmlhttpRequest:r=>{
      calls.push(r);
      r.onload({status:200,responseText:JSON.stringify(Array.from({length:21},(_,i)=>({h:i,error:'failed'})))});
    }};
  await vm.runInNewContext(source,ctx);
  const menu=menus['任务状态 / 重试'];
  for(const url of [undefined,'','/path','http://localhost:65536','https://javdb.com','https://ltxlib.dpdns.org./']){
    data.url=url;
    await menu();
    assert.equal(calls.length,0);
    assert.match(alerts.pop(),/设置 NAS/);
  }
  data.url='http://localhost:8765/';
  await menu();
  assert.equal(calls.length,1,'cannot retry an omitted task');
  assert.equal(calls[0].url,'http://localhost:8765/tasks');
  assert.equal(calls[0].timeout,10000);
  console.log('PASS no credential on invalid or site URLs and no invisible task retries');
}

{
  const code='MVSD-512',url='https://www.subtitlecat.com/subs/402/MVSD-512-zh-CN.srt';
  const root={title:code,querySelector:sel=>sel==='.detail-hero'?{
    querySelectorAll:()=>[{getAttribute:()=>url}]}:null};
  const ctx={URL,TextEncoder,onLtx:true,document:root,pageCode:()=>code,cacheKey:()=>'',GM_getValue:()=>null,
    discovery:null,verified:null};
  const sub=vm.runInNewContext(source.slice(source.indexOf('function codeMatch'),source.indexOf('function namedMagnet'))+
    source.slice(source.indexOf('function ltxSubtitle'),source.indexOf('function movieRecords'))+
    ';({ltxSubtitle,pageInfo,withPageInfo})',ctx);
  assert.equal(sub.ltxSubtitle(root,'MVSD-5120'),undefined);
  assert.equal(sub.ltxSubtitle({},code,{subtitleUrl:url}),url);
  assert.equal(sub.ltxSubtitle({},code,{subtitleUrl:url+'?x'}),undefined);
  for(const suffix of ['%20V2','-fixed','_CH','.zh','%20%5BZH%5D','-U.ja.whisperjav','%20%28extract%20from%20English%29']){
    const subtitleUrl=url.replace('-zh-CN',suffix+'-zh-CN');
    assert.equal(sub.ltxSubtitle({},code,{subtitleUrl}),subtitleUrl);
  }
  for(const suffix of ['-TEST-234','%2f..','%252f','0','%00','%3F'])
    assert.equal(sub.ltxSubtitle({},code,{subtitleUrl:url.replace('-zh-CN',suffix+'-zh-CN')}),undefined);
  const meta=sub.pageInfo(root,code,'ltx');
  assert.equal(meta.subtitle,url);
  const p={};sub.withPageInfo(p,null,code);assert.equal(p.subtitle,url);
  ctx.onLtx=false;ctx.document={};const q={};sub.withPageInfo(q,meta,code);
  assert.equal(q.subtitle,url);
  console.log('PASS LTX movie subtitle and JavDB handoff');
}
