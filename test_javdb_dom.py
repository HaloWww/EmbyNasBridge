"""Real Chromium layout, local fixture, stubbed userscript API. No downloader."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import os, re, shutil, subprocess, tempfile, threading

browser = (os.environ.get('CHROME_BIN') or shutil.which('chromium') or
           shutil.which('google-chrome') or shutil.which('chrome') or
           r'C:\Program Files\Google\Chrome\Application\chrome.exe')
if not Path(browser).is_file():
    print('SKIP Chromium not installed; set CHROME_BIN to select an existing browser')
    raise SystemExit

source = Path(__file__).with_name('nas.user.js').read_text(encoding='utf8')
page = """<!doctype html><meta charset="utf-8">
<h2 class="title"><span class="current-title">JQJ-016 JavDB sample</span></h2>
<img class="video-cover" data-src="https://c0.jdbstatic.com/covers/a/test.jpg?secret=drop">
<div class="video-detail"><div class="video-meta-panel">
 <div class="panel-block first-block"><span class="value"><a>JQJ</a>-016</span></div>
 <div class="panel-block"><strong>日期:</strong><span class="value">2025-03-12</span></div>
 <div class="panel-block"><strong>時長:</strong><span class="value">120 分鐘</span></div>
 <div class="panel-block"><strong>演員:</strong><span class="value"><a>Actor A</a> ♀ <a>Actor B</a></span></div>
 <div class="panel-block"><span class="value"><a href="/tags?c7=390">LTX破解</a></span></div>
</div></div>
<div id="magnets" hidden><div class="magnet-links" id="magnets-content"></div></div>
<script>
const test=location.pathname.slice(1), list=document.querySelector('#magnets-content');
const rows=['jqj-016','JQJ-016','JQJ-016-LTX-无水印'].map((name,i)=>
  '<div class="item"><div class="magnet-name"><a href="magnet:?xt=urn:btih:'+
  String(i+1).repeat(40)+'&amp;dn=[javdb.com]'+name+'"><span class="name">'+name+
  '</span><div class="tags">高清</div><span class="meta">4.80GB</span></a></div></div>');
list.innerHTML=rows.slice(0,2).join('');
function addLtx(){list.insertAdjacentHTML('beforeend',rows[2])}
if(test!=='late'&&test!=='empty')addLtx();
if(test!=='collapsed'&&test!=='ed-hidden')list.parentElement.hidden=false;
const file=(name,hash='a')=>'ed2k://|file|'+encodeURIComponent(name)+'|5368709123|'+hash.repeat(32)+'|/';
const rawEd=file('JQJ-016.mp4 LTX'), normalized=file('JQJ-016-LTX.mp4');
function addEd(uri=rawEd,label='JQJ-016.mp4 LTX'){
  const wrapper=document.createElement('div');
  wrapper.className='item';
  wrapper.innerHTML='<div class="magnet-name"><a><span class="name"></span><span class="meta">5 GB</span></a></div>';
  const anchor=wrapper.querySelector('a');
  anchor.setAttribute('href',uri);
  anchor.firstChild.textContent=label;
  list.append(wrapper);
  return anchor;
}
if(test.startsWith('ed-')){
  // An ordinary file, a misleading row label and a different code must not win.
  addEd(file('JQJ-016.mp4','d'),'JQJ-016.mp4');
  addEd(file('JQJ-016.mp4','b'));
  addEd(file('JQJ-016-LTX.mp4','c'),'JQJ-0169-LTX.mp4');
  addEd(file('JQJ-0169-LTX.mp4','e'));
  if(!['ed-late','ed-pending','ed-loading','ed-invalid'].includes(test))addEd(test==='ed-hidden'?encodeURIComponent(rawEd):rawEd);
  if(test==='ed-duplicate')addEd(file('JQJ-016-LTX.mp4','A'));
  if(test==='ed-many'||test==='ed-stale')addEd(file('JQJ-016-LTX-4K.mp4','f'),'JQJ-016-LTX-4K.mp4');
}
const posts=[], gets=[], queries=[], errors=[], values=new Map([['url',location.origin],['token','x'.repeat(32)]]);
const GM_getValue=(k,fallback)=>values.has(k)?structuredClone(values.get(k)):fallback;
const GM_deleteValue=k=>values.delete(k);
const listeners=[];
const onChange=tab=>(k,fn)=>listeners.push({tab,k,fn});
const setValue=tab=>(k,v)=>{
  const old=GM_getValue(k);
  values.set(k,structuredClone(v));
  for(const listener of listeners.filter(l=>l.k===k))
    setTimeout(()=>listener.fn(k,old,structuredClone(v),listener.tab!==tab),0);
};
const GM_registerMenuCommand=()=>{};
let loadMovie,clickLtx,opened=0,closed=0;
function GM_openInTab(url,opts){
  const expectsTab=['gated','auto-read','auto-wrong','lib-copy','lib-attr','lib-wrong','model-gated','model-copy',
    'ed-loading','discover-votes'].includes(test)||test.startsWith('blob-');
  if(!expectsTab||opts.active!==false||
     !url.startsWith('https://ltxlib.dpdns.org/movie/JQJ-016#bridge=')||opened++)
    throw Error('unexpected tab');
  setTimeout(()=>loadMovie(new URL(url)),50);
  return {close(){closed++}};
}
const magnet=id=>'magnet:?xt=urn:btih:'+id.repeat(40);
const remoteEd=file('JQJ-016-LTX.mp4','8');
const remote4k=file('JQJ-016-LTX-4K.mp4','9');
if(test.startsWith('model-')){
  const name='JQJ-016-UC.LTX模型破解.torrent';
  const add=(label,dn,id)=>{
    const row=document.createElement('div');
    row.className='item';
    row.innerHTML='<div class="magnet-name"><a><span class="name"></span><span class="meta">6.00GB</span></a></div>';
    const a=row.querySelector('a');
    a.setAttribute('href',magnet(id)+'&dn='+encodeURIComponent('[javdb.com]'+dn));
    a.firstChild.textContent=label;
    list.append(row);
  };
  add(name,name.replace('-016','-0169'),'6');
  add(name,'JQJ-016-UC.torrent','7');
  add('JQJ-016-UC.torrent',name,'8');
  add('JQJ-016-非LTX模型破解.torrent','JQJ-016-非LTX模型破解.torrent','9');
  if(test!=='model-mismatch')add(name,name,'c');
  if(test==='model-dup')add(name,name,'C');
  if(test==='model-ed'||test==='model-gated')addEd();
  if(test==='model-many'||test==='model-stale')add(name.replace('UC','4K'),name.replace('UC','4K'),'d');
}
let taskState=null,taskReads=0;
let finishDiscovery;
const task={h:'d'.repeat(40),code:'JQJ-016',src:'LTX',phase:'waiting',detail:'迅雷下载中',pct:37,online:true,thunder:1};
if(test==='restore'||test==='restore-error')taskState={...task,error:test==='restore-error'?'写入失败':''};
if(test==='restore-legacy')taskState={...task,src:'JavDB',phase:'indexing'};
if(test==='restore-small')taskState={...task,pct:0,received:1572864};
if(test==='restore-offline')taskState={...task,online:false};
function GM_xmlhttpRequest(r){
  if(r.url.startsWith('https://ltxlib.dpdns.org/')&&(r.headers?.Authorization||r.anonymous!==false||r.redirect!=='error'))
    errors.push('unexpected cross-origin settings');
  if(r.method==='GET'){
    gets.push(r.url);
    if(test==='model-timeout')return r.ontimeout();
    if(test==='model-403')return r.onload({status:403,finalUrl:r.url,responseText:'Access denied'});
    if(test==='model-missing')return r.onload({status:404,finalUrl:r.url,responseText:''});
    if(test.startsWith('discover-')){
      const reply=(status,responseText,finalUrl=r.url)=>r.onload({status,responseText,finalUrl});
      if(test==='discover-timeout')return r.ontimeout();
      if(test==='discover-403')return reply(403,'Forbidden');
      if(test==='discover-gate')return reply(200,'<title>Just a moment...</title>');
      if(test==='discover-unrelated')return reply(404,'','https://ltxlib.dpdns.org/movie/JQJ-0169');
      if(test==='discover-404'||(test==='discover-refresh'&&gets.length===1))return reply(404,'');
      if(test==='discover-late')return finishDiscovery=()=>reply(404,'');
      if(test==='discover-empty')return reply(200,'<h1>未找到与「JQJ-016」匹配的作品</h1>');
      const item={code:'JQJ-016',link:null,linkPending:false,linkType:null,size:7557706909,missing:false,waiting:false,pending:false};
      if(test==='discover-wrong')item.code+='9';
      if(test==='discover-pending')item.pending=true;
      if(test==='discover-direct')item.link=magnet('e');
      const data={mode:'movie',code:'JQJ-016',gated:true,firstPage:{items:[item],statusCounts:{all:1,ok:1,pending:0}}};
      if(test==='discover-zero')data.firstPage={items:[],total:0,statusCounts:{all:0,ok:0,pending:0}};
      if(test==='discover-waiting')data.firstPage.statusCounts={all:1,ok:0,pending:1};
      const html='<script id="__LTX_INIT__" type="application/json">'+JSON.stringify(data)+'</scr'+'ipt>';
      if(['discover-stale','discover-active','discover-busy'].includes(test))return finishDiscovery=()=>reply(200,html);
      return reply(200,html);
    }
    if(test.startsWith('rank-')){
      if(test!=='rank-ltx')return r.onload({status:404,finalUrl:r.url,responseText:''});
      const data={mode:'movie',code:'JQJ-016',items:[{code:'JQJ-016',link:magnet('a')}]};
      return r.onload({status:200,finalUrl:r.url,responseText:JSON.stringify(data)});
    }
    if(test==='model-gated'){
      const item={code:'JQJ-016',link:null,linkType:null,linkPending:false,missing:false,size:8498410750};
      return r.onload({status:200,finalUrl:r.url,responseText:JSON.stringify({mode:'movie',gated:true,code:item.code,firstPage:{items:[item]}})});
    }
    if(test.startsWith('lib-')||test==='ed-loading'||test==='model-copy'){
      if(test==='ed-loading')addEd();
      const title=test==='lib-other'?'JQJ-0169':'JQJ-016';
      const caption=test==='lib-download'?'复制 ED2K 并打开迅雷':test==='model-copy'?'复制磁力':'复制 ED2K';
      const responseText='<h1>'+title+'</h1><div class="resource-acts"><button class="res-btn copy-btn">'+caption+'</button></div>';
      return r.onload({status:200,finalUrl:r.url,responseText});
    }
    if(test==='ed-pending')addEd();
    if(test==='ed-invalid'||test==='ed-503')return r.onload({status:503,finalUrl:r.url,responseText:''});
    if(test.startsWith('ed-')){
      const links=[remoteEd];
      if(test==='ed-many'||test==='ed-stale')links.push(remote4k);
      if(test==='ed-duplicate')links.push(remoteEd);
      return r.onload({status:200,finalUrl:r.url,responseText:JSON.stringify({items:[{code:'JQJ-016',resources:links.map(link=>({link}))}]})});
    }
    const href=magnet('a')+'&amp;dn=JQJ-016-LTX.mp4';
    let responseText='<h1>JQJ-016</h1>'+(test==='empty'?'':'<a href="'+href+'">JQJ-016</a>');
    if(test==='visible')responseText+='<script type="application/ld+json">'+JSON.stringify([
      {'@type':'Movie',name:'JQJ-0169 Wrong',actor:[{name:'Wrong'}]},
      {'@type':'Movie',name:'JQJ-016 Structured',actor:[{name:'Actor X'}]}])+'</scr'+'ipt>';
    if(['catalog','pending','gated','auto-read','auto-wrong'].includes(test)||test.startsWith('blob-')){
      const code='JQJ-016',items=[{code:'JQJ-0169',link:magnet('d')},test==='catalog'?
        {code,metadata:{title:'LTX sample',actors:[{name:'Actor L'}],cookie:'drop',coverUrl:'https://ltxlib.dpdns.org/img/a.jpg'},
               resources:[{type:'magnet',name:'JQJ-0169.mp4',link:magnet('f')},
                         {type:'magnet',link:magnet('d')+'&dn=JQJ-017.mp4'},
                         {type:'magnet',link:magnet('c')}]}:{code,linkPending:true,link:''}];
      const data={mode:'movie',code,gated:test!=='pending',firstPage:{items}};
      responseText='<script id="__LTX_INIT__" type="application/json">'+JSON.stringify(data)+'</scr'+'ipt>';
    }
    return r.onload({status:200,finalUrl:r.url,responseText});
  }
  if(r.method==='POST'&&r.url==='https://ltxlib.dpdns.org/api/items/query'){
    queries.push(JSON.parse(r.data));
    const items=[{code:'JQJ-016',link:magnet('e')}];
    return r.onload({status:200,finalUrl:r.url,responseText:JSON.stringify({items})});
  }
  if(r.url===location.origin+'/tasks'){
    taskReads++;
    const payload=JSON.parse(r.data);
    if(payload.code!=='JQJ-016'&&payload.h!==task.h)errors.push('wrong task lookup');
    if(payload.h)return r.onload({status:200,responseText:JSON.stringify([taskState])});
    if(test==='restore-timeout'&&taskReads===1)return r.ontimeout();
    const data=[{...task,code:'JQJ-0169',h:'b'.repeat(40)},...['done','skipped','cancelled'].map(phase=>({...task,phase,h:'e'.repeat(40)}))];
    if(taskState)data.push(test==='restore-legacy'?{h:task.h,code:task.code,src:taskState.src,phase:taskState.phase}:taskState);
    return r.onload({status:200,responseText:JSON.stringify(data)});
  }
  if(r.url===location.origin+'/add'){
    posts.push(JSON.parse(r.data));
    if(test==='restore-submit'||test==='restore-lost'){
      taskState=task;
      list.innerHTML='';
      if(test==='restore-lost')return r.ontimeout();
      return r.onload({status:200,responseText:JSON.stringify({phase:'queued',h:task.h})});
    }
    if(test==='ed-repaint')list.lastElementChild.remove();
    if(test==='ed-conflict'){
      list.lastElementChild.querySelector('a').setAttribute('href',file('JQJ-016-LTX.mp4','b'));
      return r.onload({status:200,responseText:'{"conflict":true,"hits":[]}'});
    }
  }
  else if(r.url!==location.origin+'/status')errors.push('unexpected URL');
  r.onload({status:200,responseText:r.url.endsWith('/status')?'{"count":0,"ltx":false}':'{"phase":"queued"}'});
}
function alert(s){errors.push(s)}
function prompt(){throw Error('Unexpected prompt')}
</script>
<script>
function install(location, document, unsafeWindow, tab) {
  const GM_addValueChangeListener=onChange(tab), GM_setValue=setValue(tab);
  return """ + source[source.index('(async function(){'):] + """
}
</script>
<script>
(async()=>{
  const attached=['attached','writeText','readonly'].includes(test);
  let copies=0;
  const clipboard={write:async()=>{errors.push('clipboard write')},writeText:async()=>{errors.push('clipboard writeText')}};
  const original={...clipboard};
  loadMovie=async url=>{
    // Isolated DOM and clipboard, with the labels shown on the LTXLib detail page.
    const doc=document.implementation.createHTMLDocument('JQJ-016');
    doc.body.innerHTML='<main><h1>JQJ-016 LTX title</h1><div class="resource-acts">'+
      '<button class="copy-btn" title="复制番号 JQJ-016">复制番号</button>'+
      '<button class="copy-btn" title="添加到 aria2">添加到下载</button>'+
      '<button class="res-btn copy-btn" title="JQJ-016 [LTX模型破解]">复制 磁力</button></div></main>';
    const [code,download,copy]=doc.querySelectorAll('button');
    if(test.startsWith('lib-')||test==='ed-loading'){
      copy.innerText='复制 ED2K';
      copy.removeAttribute('title');
      if(test==='lib-attr')copy.dataset.link=encodeURIComponent(rawEd);
    }
    if(test.startsWith('auto-')||test.startsWith('blob-')||test==='gated'||test==='model-gated'||test==='model-copy'){
      copy.removeAttribute('title');
      const related=doc.createElement('button');
      related.className='copy-btn';related.title='';related.textContent='复制 磁力';
      related.onclick=()=>errors.push('recommendation clicked');
      doc.querySelector('main').append(related);
    }
    code.onclick=download.onclick=()=>errors.push('clicked unrelated control');
    copy.onclick=async()=>{
      copies++;
      if(test==='ed-loading')return setTimeout(()=>clipboard.writeText(remoteEd),20);
      if(test.startsWith('lib-'))return setTimeout(()=>clipboard.writeText(test==='lib-wrong'?rawEd.replace('JQJ-016','JQJ-0169'):rawEd),20);
      if(test==='writeText')return setTimeout(()=>clipboard.writeText(magnet('b')),75);
      const delay=test==='blob-slow'?6700:test==='blob-timeout'?15000:75;
      const text=test==='blob-invalid'?'magnet:?xt=urn:btih:bad':magnet('b')+(test==='auto-wrong'?'&dn=JQJ-0169':'');
      const payload=new Promise(resolve=>setTimeout(()=>resolve(new Blob([text],{type:'text/plain'})),delay));
      await clipboard.write([new ClipboardItem({'text/plain':payload})]);
    };
    await install(url,doc,
      {navigator:{clipboard},Blob,ClipboardItem,Promise,document:doc},'ltx');
    clickLtx=()=>doc.querySelector('#nasBridgeStatus button').onclick({isTrusted:true,preventDefault(){},stopPropagation(){}});
  };
  if(attached||test==='wrong-tab')
    await loadMovie(new URL('https://ltxlib.dpdns.org/movie/'+(test==='wrong-tab'?'JQJ-0169':'JQJ-016')));
  // GZdnBJ has only the LTX top-250 badge, alongside an unrelated annual ranking.
  const rankCase=test.startsWith('rank-');
  const panel=document.querySelector('.video-meta-panel');
  if(test.startsWith('discover-')){
    panel.querySelector('a[href*="/tags?"]').remove();
    if(test==='discover-active')taskState=task;
    if(test==='discover-votes')panel.insertAdjacentHTML('beforeend',
      '<div class="review-buttons"><a class="button crack-request-btn">想看破解版<span>17</span></a></div>');
  }
  if(rankCase){
    panel.querySelector('a[href*="/tags?"]').remove();
    panel.insertAdjacentHTML('beforeend','<div class="panel-block"><div class="control ranking-tags">'+
      '<a class="tags has-addons" href="/rankings/top?t=y2025"><span class="tag">No.24</span>JavDB 2025年度TOP250</a>'+
      '<a class="tags has-addons" href="/rankings/top?t=ltx"><span class="tag is-dark">No.180</span>'+
      '<span class="tag is-warning tooltip">JavDB LTX破解影片TOP250</span></a></div></div>');
    const badge=panel.querySelector('a[href$="=ltx"]');
    if(test==='rank-wish')panel.insertAdjacentHTML('beforeend','<div class="review-buttons"><a>想看破解版 2</a></div>');
    if(test==='rank-external')badge.href='https://example.org/rankings/top?t=ltx';
    if(test==='rank-navigation')document.body.append(badge.parentElement);
    if(test==='rank-change')badge.href='/rankings/top?t=ltx_request';
  }
  if(test==='standalone'){
    await loadMovie(new URL('https://ltxlib.dpdns.org/movie/JQJ-016'));
    if(posts.length||gets.length||copies)throw Error('LTX page sent without click');
    await clickLtx();
    const job=posts[0];
    if(posts.length!==1||job?.src!=='LTX'||job.magnet!==magnet('b')||gets.length||queries.length||
       job.page?.ltx?.title!=='LTX title'||job.page.javdb||copies!==1||errors.length)throw Error('LTX page payload '+JSON.stringify(job));
    document.body.dataset.result='pass';return;
  }
  await install(location,document,window,'javdb');
  const bar=document.getElementById('nasBridgeStatus');
  const actions=bar.children[2];
  const click=b=>b.onclick({isTrusted:true,preventDefault(){},stopPropagation(){}});
  const send=()=>click(actions.firstElementChild);
  if(test.startsWith('discover-')){
    const status=bar.children[1],verify=bar.lastElementChild;
    const tick=()=>new Promise(resolve=>setTimeout(resolve,10));
    const check=(text,show=false,count=1)=>{
      if(!status.textContent.includes(text)||actions.childElementCount!==Number(show)||verify.hidden===show||
         gets.length!==count||gets.some(url=>url!=='https://ltxlib.dpdns.org/movie/JQJ-016')||queries.length||
         posts.length||opened||copies||errors.length||values.size!==2)
        throw Error('unexpected discovery '+gets.length+' '+bar.innerText+' '+errors.join());
    };
    if(finishDiscovery){
      if(test!=='discover-active')check('查询中');
      if(test==='discover-late')panel.insertAdjacentHTML('beforeend','<div class="panel-block"><span class="value"><a href="/tags?c7=390">LTX破解</a></span></div>');
      if(test==='discover-stale')panel.querySelector('.first-block .value').textContent='JQJ-0169';
      if(test==='discover-busy'){
        panel.append(document.createElement('i'));
        await click(bar.children[3]);
        check('查询中');
      }
      await tick();
      finishDiscovery();
      await tick();
    }
    if(test==='discover-active'){
      if(!actions.querySelector('button:disabled')||!actions.innerText.includes('37%')||list.querySelector('button')||
         posts.length||gets.length!==1||opened||!status.textContent.includes('有版本'))throw Error('active task lost');
    }else if(test==='discover-stale')check('查询中');
    else if(test==='discover-refresh'){
      check('无破解版');
      document.dispatchEvent(new Event('visibilitychange'));
      await tick();
      check('无破解版');
      await click(bar.children[3]);
      check('有版本',true,2);
    }else if(['discover-empty','discover-404','discover-zero'].includes(test))check('无破解版');
    else if(['discover-direct','discover-votes','discover-busy','discover-late','discover-listed'].includes(test)){
      check('有版本',true);
      if(['discover-direct','discover-votes'].includes(test)){
        await send();
        const direct=test==='discover-direct';
        if(gets.length!==1||queries.length||posts.length!==1||posts[0].src!=='LTX'||posts[0].magnet!==magnet(direct?'e':'b')||
           opened!==Number(!direct)||closed!==opened||copies!==opened||errors.length)throw Error('lost discovery or wrong source '+bar.innerText);
      }
    }else check('请重新检查');
    document.body.dataset.result='pass';
    return;
  }
  if(rankCase){
    const status=bar.children[1],verify=bar.lastElementChild;
    const check=(value,show=value==='有版本')=>{
      const count=['rank-ltx','rank-wish'].includes(test)?0:1;
      if(status.textContent!=='LTX：'+value||actions.childElementCount!==Number(show)||verify.hidden===show||
         gets.length!==count||queries.length||posts.length||opened||errors.length)throw Error('incorrect rank state '+bar.innerText);
    };
    if(test==='rank-ltx'){
      check('有版本');
      await send();
      if(gets.length!==1||gets[0]!=='https://ltxlib.dpdns.org/movie/JQJ-016'||posts.length!==1||
         posts[0].src!=='LTX'||posts[0].magnet!==magnet('a')||errors.length)throw Error('wrong LTX source');
    }else if(test==='rank-change'){
      check('无破解版');
      const badge=panel.querySelector('a[href$="ltx_request"]');
      badge.href='/rankings/top?order=desc&t=ltx';
      await new Promise(resolve=>setTimeout(resolve,10));
      check('有版本');
      const stale=actions.firstElementChild;
      badge.remove();
      await click(stale);
      check('无破解版');
    }else check(test==='rank-wish'?'有版本':'无破解版');
    document.body.dataset.result='pass';
    return;
  }
  if(test.startsWith('model-')){
    if(gets.length||posts.length||actions.textContent!=='自动发送 LTX 到虚拟机迅雷')throw Error('lookup before click or incorrect header');
    const manual=test==='model-row'||test==='model-stale';
    if(manual){
      const row=list.lastElementChild,btn=row.querySelector('button');
      if(test==='model-stale')row.querySelector('a').setAttribute('href',magnet('f'));
      await click(btn);
    }else await send();
    const job=posts[0];
    const blocked=['model-403','model-timeout','model-missing'].includes(test);
    const background=test==='model-gated'||test==='model-copy';
    const pick=manual?'c':background?'b':'a';
    if(errors.length||queries.length||opened!==Number(background)||copies!==opened||closed!==opened||
       gets.length!==Number(!manual)||gets.some(url=>url!=='https://ltxlib.dpdns.org/movie/JQJ-016')||
       posts.length!==Number(!blocked&&test!=='model-stale')||
       (blocked&&!bar.textContent.includes('未提交任务'))||
       (job&&(job.src!=='LTX'||job.code!=='JQJ-016'||job.ed2k||job.magnet!==magnet(pick)||
        job.sizeBytes!==(manual?6*2**30:undefined))))
      throw Error('incorrect LTXLib priority '+gets.length+'/'+posts.length+' '+bar.innerText);
    document.body.dataset.result='pass';
    return;
  }
  if(test.startsWith('restore')){
    const expect=s=>{
      if(!actions.textContent.includes(s)||!actions.querySelector('button:disabled')||list.querySelector('button'))
        throw Error('lost state '+s+' / '+bar.innerText);
    };
    const refresh=()=>click(bar.children[3]);
    const submitting=['restore-submit','restore-lost'].includes(test);
    if(test==='restore-timeout'){
      if(!actions.textContent.includes('无法确认下载状态')||list.querySelector('button'))throw Error('unsafe timeout');
      await refresh();
    }
    if(submitting){
      await click(list.querySelector('button'));
      if(!actions.querySelector('button:disabled'))throw Error('missing receipt after row removal');
      await refresh();
    }else if(!taskState){
      if(!actions.textContent.includes('自动发送')||!list.querySelector('button'))throw Error('stale history');
      taskState=task;
      setValue('other')('nas:last-submit',{code:task.code});
      await new Promise(r=>setTimeout(r,10));
    }
    const label={'restore-error':'写入失败','restore-offline':'离线','restore-legacy':'普通版 · 等待 Emby 核对','restore-small':'已收到 1.5 MiB'}[test]||'迅雷下载中 37%';
    expect(label);
    addLtx();
    document.querySelector('.video-meta-panel a[href*="/tags"]').remove();
    await new Promise(r=>setTimeout(r,10));
    expect(label);
    if(gets.length)throw Error('active task reacted to a removed category');
    // Each explicit check now queries the unmarked movie. Its positive result
    // must not unlock a task in cleanup, but does restore the button on cancel.
    taskState={...task,phase:'cleanup'};
    await refresh();
    expect('清理下载副本');
    if(gets.length!==1)throw Error('unexpected lookup count during cleanup');
    taskState={...task,phase:'cancelled'};
    await refresh();
    if(!list.querySelector('button:not(:disabled)')||!actions.querySelector('button:not(:disabled)')||
       actions.textContent!=='自动发送 LTX 到虚拟机迅雷'||gets.length!==2||queries.length||opened||errors.length||posts.length!==Number(submitting))
      throw Error('unexpected submission, stale lock or lookup '+errors.join(','));
    document.body.dataset.result='pass';
    return;
  }
  if(actions.childElementCount!==1||!actions.textContent.includes('自动发送 LTX 到虚拟机迅雷'))
    throw Error('ambiguous primary action');
  if(test.startsWith('blob-')){
    await click(bar.lastElementChild);
    const expected={'blob-slow':'已核对磁力 1 条','blob-timeout':'等待超时','blob-invalid':'链接格式'}[test];
    if(!bar.textContent.includes(expected)||posts.length||errors.length||gets.length!==1||queries.length||
       opened!==1||closed!==1||copies!==1||values.size!==2||clipboard.write!==original.write||
       clipboard.writeText!==original.writeText)throw Error('incorrect async copy result '+bar.innerText);
    document.body.dataset.result='pass';
    return;
  }
  if(gets.length||posts.length||copies)throw Error('unexpected request on page load');
  if(test==='late')addLtx(); // Same tick, before MutationObserver delivery.
  if(test.startsWith('lib-')){
    await send();
    const ok=['lib-copy','lib-attr'].includes(test);
    const tab=ok||test==='lib-wrong';
    if(gets.length!==1||queries.length||opened!==Number(tab)||opened!==closed||copies!==Number(tab&&test!=='lib-attr')||
       posts.length!==Number(ok)||(ok&&(posts[0].src!=='LTX'||posts[0].ed2k!==normalized))||
       errors.length||clipboard.writeText!==original.writeText||values.has('ltx:request'))
      throw Error('wrong dynamic ED2K handling: '+opened+'/'+copies+'/'+posts.length+' / '+errors.join(', ')+' / '+bar.innerText);
    document.body.dataset.result='pass';
    return;
  }else if(test.startsWith('ed-')){
    if(test==='ed-late')addEd();
    const manual=test==='ed-row'||test==='ed-conflict';
    const btn=manual?list.lastElementChild.querySelector('button'):actions.firstElementChild;
    if(manual)await click(btn);
    else await Promise.all([send(),click(btn)]);
    if(test==='ed-many'||test==='ed-stale'){
      const options=actions.querySelectorAll('button');
      if(posts.length||options.length!==2||!options[1].title.includes('4K'))throw Error('expected ED2K choices');
      if(test==='ed-stale')document.querySelector('.video-meta-panel a[href*="/tags"]').remove();
      await click(options[1]);
    }
    const skip=['ed-stale','ed-invalid','ed-503'].includes(test);
    const chosen=manual?normalized:test==='ed-many'?remote4k:remoteEd;
    if(posts.length!==Number(!skip)||(!skip&&(posts[0].code!=='JQJ-016'||posts[0].src!=='LTX'||
       posts[0].ed2k!==chosen||posts[0].magnet||posts[0].sizeBytes!==5368709123)))
      throw Error('wrong ED2K submission: '+posts.length+' / '+bar.innerText);
    if(test==='ed-repaint'&&!btn.textContent.includes('中转已接收'))throw Error('lost accepted status');
    if(test==='ed-conflict'&&(!btn.disabled||!btn.textContent.includes('资源已变化')))throw Error('stale resource conflict');
    // Removing the category invalidates the old choices and starts one status check.
    const expectedGets=Number(!manual)+Number(test==='ed-stale');
    if(gets.length!==expectedGets||queries.length||opened!==Number(test==='ed-loading')||closed!==opened||copies!==opened||errors.length)
      throw Error('unexpected side effects: '+gets.length+' lookups; '+errors.join(', '));
    document.body.dataset.result='pass';
    return;
  }else if(test==='empty'){
    await send();
    if(posts.length||!bar.textContent.includes('HTTP 200'))throw Error('expected empty lookup: '+bar.innerText);
    addLtx();
    await new Promise(resolve=>setTimeout(resolve,10));
    await send();
    if(posts.length||!bar.textContent.includes('HTTP 200'))throw Error('used JavDB after failed lookup');
  }else if(test==='auto-wrong'){
    await send();
    if(posts.length||!bar.textContent.includes('番号不符'))throw Error('wrong code accepted or misreported');
  }else if(test==='ordinary'||test==='row'){
    const buttons=list.querySelectorAll('.item button');
    if(buttons.length!==3)throw Error('missing row buttons');
    await click(buttons[test==='ordinary'?0:2]);
  }else if(test==='readonly'||test==='auto-read'){
    await click([...bar.querySelectorAll('button')].find(b=>b.textContent==='只读核对 LTXLib'));
    if(posts.length||!bar.textContent.includes('已核对磁力 1 条')||!bar.textContent.includes('未提交任务')||
       !bar.textContent.includes(test==='auto-read'?'LTXLib 临时详情页':'LTXLib 已打开的详情页')||bar.textContent.includes('magnet:')||values.size!==2)
      throw Error('failed read-only lookup: '+bar.innerText);
    if(test==='auto-read'){
      await send();
      if(posts.length!==1||posts[0].magnet!==magnet('b'))throw Error('verified link not reused');
    }
  }else await send();
  const auto=['gated','auto-read','auto-wrong'].includes(test);
  if(opened!==Number(auto)||closed!==opened)throw Error('temporary tab lifecycle');
  if(!['empty','auto-read','auto-wrong','readonly'].includes(test)){
    const job=posts[0], ordinary=test==='ordinary', row=ordinary||test==='row';
    const info=job?.page?.javdb;
    if(info?.title!=='JavDB sample'||info.actors?.join()!=='Actor A,Actor B'||info.date!=='2025-03-12'||
       info.runtime!==120||info.cover!=='https://c0.jdbstatic.com/covers/a/test.jpg'||JSON.stringify(job.page).includes('drop'))
      throw Error('wrong metadata '+JSON.stringify(job?.page));
    if(test==='catalog'&&(job.page.ltx?.title!=='LTX sample'||job.page.ltx.actors?.join()!=='Actor L'))throw Error('no init metadata');
    if(test==='visible'&&(job.page.ltx?.title!=='Structured'||job.page.ltx.actors?.join()!=='Actor X'))throw Error('wrong linked data');
    if(attached&&job.page.ltx?.title!=='LTX title')throw Error('lost tab metadata');
    const id=attached||auto?'b':({ordinary:'1',row:'3',catalog:'c',pending:'e'})[test]||'a';
    if(posts.length!==1||job?.src!==(ordinary?'JavDB':'LTX')||job.code!=='JQJ-016'||
       job.magnet!==magnet(id)||job.sizeBytes!==(row?Math.ceil(4.80*1024**3):undefined))
      throw Error('wrong resource: '+gets.length+' lookups, '+posts.length+' submissions; '+bar.innerText);
  }
  const expected=attached||test==='row'||test==='ordinary'?0:test==='empty'?2:1;
  if(gets.length!==expected||gets.some(url=>url!=='https://ltxlib.dpdns.org/movie/JQJ-016'))
    throw Error('unexpected GETs: '+gets.join(', '));
  if(queries.length!==Number(test==='pending')||queries.some(q=>q.limit!==1||q.wantCodes?.join()!=='JQJ-016'))
    throw Error('unexpected LTXLib item query');
  if([...values.keys()].some(k=>k==='ltx:request'||k.startsWith('lookup:')))
    throw Error('stale lookup request');
  if(errors.length||copies!==Number(attached||auto)||clipboard.writeText!==original.writeText||clipboard.write!==original.write)
    throw Error('unexpected side effects: '+copies+' copies; '+errors.join(', '));
  document.body.dataset.result='pass';
})().catch(e=>document.body.dataset.error=e.message);
</script>"""

class Fixture(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_GET(self):
        if self.path not in cases:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type','text/html; charset=utf-8')
        self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'none'")
        self.end_headers()
        content=page
        if self.path.startswith('/auto-') or self.path=='/gated':
            content=content.replace('JQJ','IPX').replace('-016','-177')
        if self.path.startswith('/model-'):
            content=content.replace('JQJ','SONE').replace('-016','-576')
        if self.path.startswith('/rank-'):
            content=content.replace('JQJ','MIDA').replace('-016','-117')
        if self.path.startswith('/blob-'):
            content=content.replace('JQJ','MIDA').replace('-016','-234')
        if self.path.startswith('/discover-'):
            content=content.replace('JQJ','PRED').replace('-016','-785')
        self.wfile.write(content.encode())

cases=('/standalone','/catalog','/ordinary','/attached','/discover-votes','/discover-listed','/discover-direct','/discover-wrong','/discover-pending','/discover-empty',
       '/discover-404','/discover-zero','/discover-waiting','/discover-403','/discover-timeout','/discover-gate','/discover-unrelated','/discover-refresh',
       '/discover-late','/discover-busy','/discover-stale','/discover-active',
       '/rank-ltx','/rank-wish','/rank-external','/rank-navigation','/rank-change',
       '/blob-slow','/blob-timeout','/blob-invalid',
       '/model-main','/model-mismatch','/model-ed','/model-dup','/model-many','/model-stale','/model-row',
       '/model-gated','/model-copy','/model-403','/model-timeout','/model-missing','/ed-503',
       '/restore','/restore-legacy','/restore-small','/restore-error','/restore-offline','/restore-timeout','/restore-other-tab','/restore-submit','/restore-lost',
       '/ed-top','/ed-row','/ed-hidden','/ed-late','/ed-pending','/ed-duplicate','/ed-many','/ed-stale','/ed-invalid',
       '/ed-loading','/ed-repaint','/ed-conflict','/lib-copy','/lib-attr','/lib-wrong','/lib-other','/lib-download',
       '/visible','/collapsed','/late','/empty','/row','/pending','/gated','/auto-read','/auto-wrong',
       '/writeText','/readonly','/wrong-tab')
with tempfile.TemporaryDirectory() as tmp,ThreadingHTTPServer(('127.0.0.1',0),Fixture) as server:
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    try:
        for case in cases:
            args=[browser,'--headless=new','--disable-background-networking','--no-first-run',
                  '--no-default-browser-check','--disable-extensions','--disable-sync',
                  '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
                  '--user-data-dir='+tmp,'--dump-dom','--virtual-time-budget=30000',
                  f'http://127.0.0.1:{server.server_port}'+case]
            run=subprocess.run(args,capture_output=True,timeout=35,check=True)
            body=re.search(r'<body[^>]*>',run.stdout.decode('utf8','replace'))
            assert body and 'data-result="pass"' in body[0],(case,body and body[0])
            print('PASS Chromium',case)
    finally:
        server.shutdown()
        thread.join()
