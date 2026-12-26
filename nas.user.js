// ==UserScript==
// @name         Emby NAS Bridge
// @version      0.6.4
// @match        https://javdb.com/v/*
// @match        https://ltxlib.dpdns.org/movie/*
// @grant        unsafeWindow
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM_deleteValue
// @grant        GM_registerMenuCommand
// @grant        GM_xmlhttpRequest
// @grant        GM_openInTab
// @connect      192.168.8.10
// @connect      localhost
// @noframes
// @run-at       document-idle
// ==/UserScript==
(async function(){
'use strict';
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
function links(root) {
  const seen=new Map();
  for(const a of root.querySelectorAll('a[href^="magnet:"], [data-magnet], [data-clipboard-text^="magnet:"]')){
    const magnet=a.dataset.magnet||a.dataset.clipboardText||a.href;
    const key=magnet?.match(/[?&]xt=urn:btih:([0-9a-f]{40}|[a-z2-7]{32})(?:&|$)/i)?.[1];
    if(key) seen.set(key.toLowerCase(),{magnet,label:(a.closest('.item, tr, li')||a).innerText.trim().replace(/\s+/g,' ').slice(0,135)+' · '+key.slice(0,8)});
  }
  return [...seen.values()];
}
// Only observe the selected button's synchronous output. Never read the OS clipboard.
function buttonMagnet(button, match){
  let value;
  const clip=unsafeWindow.navigator.clipboard;
  if(!clip||typeof clip.writeText!=='function')return;
  const old=Object.getOwnPropertyDescriptor(clip,'writeText');
  const write=clip.writeText.bind(clip);
  function receive(text){
    if(typeof text!=='string'||!/^magnet:\?/i.test(text))return false;
    const parsed=new URL(text);
    const hash=parsed.searchParams.getAll('xt').find(v=>/^urn:btih:([a-f0-9]{40}|[a-z2-7]{32})$/i.test(v));
    const dn=parsed.searchParams.get('dn');
    if(hash&&(!dn||match.test(dn)))value='magnet:?xt='+hash;
    return true;
  }
  const onCopy=e=>{
    const el=document.activeElement;
    if(el?.tagName==='TEXTAREA'&&receive(el.value))e.preventDefault();
  };
  try{
    Object.defineProperty(clip,'writeText',{configurable:true,value:text=>
      receive(text)?Promise.resolve():write(text)});
    document.addEventListener('copy',onCopy,true);
    button.click();
  }finally{
    document.removeEventListener('copy',onCopy,true);
    if(old)Object.defineProperty(clip,'writeText',old);
    else delete clip.writeText;
  }
  return value;
}
if(location.hostname==='ltxlib.dpdns.org'){
  const id=location.hash.match(/^#bridge=([0-9a-f-]{36})$/)?.[1];
  if(!id) return;
  const key='lookup:'+id, req=GM_getValue(key);
  if(!req||req.expires<Date.now()||location.pathname!='/movie/'+req.code)return;
  let result={error:'LTX 页面未能确认，请检查登录、访问限制或手动选择'};
  for(let i=0;i<30&&Date.now()<req.expires;i++){
    if(i)await sleep(100);
    if(!GM_getValue(key))return;
    if(location.pathname!='/movie/'+req.code) return;
    const page=document.querySelector('main')||document.body;
    const title=[document.title,...Array.from(page.querySelectorAll('h1,h2'),x=>x.innerText)].join(' ').toUpperCase();
    const text=(page.innerText||'')+' '+(document.body?.innerText||'');
    const hint=title+' '+text.slice(0,300);
    const missing=(title+' '+text).normalize('NFKC').replace(/\s+/g,'').toUpperCase();
    if(missing.includes('未找到与「'+req.code+'」匹配的作品')){
      result={missing:true,error:'LTX：没有对应资源'};break;
    }
    if(/403 FORBIDDEN|ACCESS DENIED|JUST A MOMENT|访问受限|请先登录|请验证您是真人/i.test(hint)){result={error:'LTX：访问受限'};break;}
    if(/404 NOT FOUND|影片不存在|未找到影片|找不到该影片|没有找到相关影片|暂无资源|未找到相关资源/i.test(hint)){result={missing:true,error:'LTX：没有对应资源'};break;}
    if(!new RegExp('(^|[^A-Z0-9])'+req.code+'(?![A-Z0-9])').test(title))continue;
    const codePattern=new RegExp('(^|[^A-Z0-9])'+req.code+'(?![A-Z0-9])','i');
    const copies=[...page.querySelectorAll('.resource-acts button.copy-btn[title]')]
      .filter(b=>codePattern.test(b.title)&&/磁力|magnet/i.test(b.innerText));
    if(copies.length){
      const found=new Map();
      for(const button of copies){
        if(location.pathname!='/movie/'+req.code||!GM_getValue(key)||Date.now()>req.expires)return;
        try{
          const magnet=buttonMagnet(button,codePattern);
          if(magnet)found.set(magnet.toLowerCase(),{magnet,label:button.title+' · '+magnet.slice(-8)});
        }catch{ /* fall back to verified links or explicit JavDB selection */ }
      }
      if(!found.size){result={error:'LTX 按钮未返回可验证的磁力，未自动发送'};break;}
      result={rows:[...found.values()]};
      break;
    }
    const rows=links(page);
    if(rows.length){
      const match=new RegExp('(^|[^A-Z0-9])'+req.code+'(?![A-Z0-9])','i');
      const exact=rows.filter(x=>match.test(x.label)||match.test(new URL(x.magnet).searchParams.get('dn')||''));
      if(exact.length){result={rows:exact};break;}
      result={error:'LTX 链接无法核对番号，未自动发送'};break;
    }
  }
  if(GM_getValue(key)) GM_setValue(key,{...req,result});
  return;
}
GM_registerMenuCommand('设置 NAS 接口',()=>{
  const url=prompt('服务地址（换域名时同步修改 @connect）',GM_getValue('url','http://192.168.8.10:8765'));
  if(!url||!/^https?:\/\/[\w.-]+(:\d+)?\/?$/.test(url))return;
  const token=prompt('独立服务令牌，不是 Emby 密钥');
  if(token?.length>=32){GM_setValue('url',url.replace(/\/$/,''));GM_setValue('token',token)}
});
function api(path,data){
  return new Promise((resolve,reject)=>GM_xmlhttpRequest({
    method:'POST',url:GM_getValue('url')+path,anonymous:true,redirect:'error',
    timeout:path==='/status'?10000:90000,headers:{Authorization:'Bearer '+GM_getValue('token'),'Content-Type':'application/json'},
    data:JSON.stringify(data),onload:r=>{
      try{const v=JSON.parse(r.responseText);if(v.error)reject(Error(v.error));else resolve(v)}
      catch{reject(Error('NAS HTTP '+r.status))}
    },onerror:()=>reject(Error('无法连接 NAS')),ontimeout:()=>reject(Error(path==='/status'?'查询超时，请点刷新重试':'请求超时，请查看任务'))
  }));
}
GM_registerMenuCommand('任务状态 / 重试',async()=>{
  try{
    const rows=await api('/tasks',{});
    const i=prompt(rows.slice(0,20).map((t,i)=>(i+1)+' '+t.code+' '+t.src+' '+t.phase+' '+t.error).join('\n')+'\n输入失败任务序号重试，或取消');
    if(i&&rows[i-1]?.error)await api('/retry',{h:rows[i-1].h});
  }catch(e){alert(e.message)}
});
async function lookup(code,force=false){
  const cache='ltx:064:'+code;
  const prev=GM_getValue(cache);
  if(!force&&prev?.expires>Date.now())return prev.hit;
  const id=crypto.randomUUID(),key='lookup:'+id;
  const expires=Date.now()+3000;
  GM_setValue(key,{code,expires});
  let tab;
  try{
    tab=GM_openInTab('https://ltxlib.dpdns.org/movie/'+code+'#bridge='+id,{active:false,insert:true});
    for(let i=0;i<60&&Date.now()<expires;i++){
      await sleep(50);
      const val=GM_getValue(key);
      if(val?.result){
        const hit=val.result;
        if(hit.rows?.length||hit.missing)GM_setValue(cache,{hit,expires:Date.now()+60000});
        return hit;
      }
    }
    return {error:'LTX 查询超时，未确认是否有版本'};
  }finally{GM_deleteValue(key);tab?.close()}
}
const field=document.querySelector('.video-meta-panel .first-block .value');
if(!field||document.getElementById('nasBridgeStatus'))return;
const code=field.innerText.trim().toUpperCase();
if(!/^[A-Z0-9]{2,18}(-[A-Z0-9]{1,12}){1,3}$/.test(code))return;
const make=(tag,text='')=>{const e=document.createElement(tag);e.textContent=text;return e};
const bar=make('div'),library=make('span'),ltx=make('span'),actions=make('span'),refresh=make('button','重新检查');
bar.id='nasBridgeStatus';
bar.style.cssText='display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding:8px 0;font-size:14px';
bar.setAttribute('aria-live','polite');
refresh.type='button';refresh.className='button is-small is-light';
bar.append(library,ltx,actions,refresh);
(field.closest?.('.panel-block')||field).after(bar);
let busy=false,observer;
const buttons=new Set();
async function send(event,button,src,item){
  if(!event.isTrusted||busy||field.innerText.trim().toUpperCase()!==code)return;
  if(!GM_getValue('token'))return alert('请先在油猴菜单中设置 NAS 接口');
  busy=true;
  const old=button.textContent;
  button.disabled=true;button.textContent='发送中…';
  try{
    const p={code,src,magnet:item.magnet};
    let r=await api('/add',p);
    if(r.conflict){
      const upgrade=r.upgrade&&src==='LTX';
      const mode=prompt(code+' 已存在\n'+r.hits.map(x=>x.name).join('\n')+'\n输入 1 独立保留新版'+(upgrade?'，2 升级，收录后删除旧版':'')+'，取消则跳过');
      if(mode!=='1'&&!(upgrade&&mode==='2'))return;
      r=await api('/add',{...p,mode:mode==='1'?'version':'upgrade'});
    }
    if(r.error||r.phase==='cancelled')throw Error(r.error||'任务已取消');
    button.textContent=r.phase==='skipped'?'已有普通版，已跳过':r.phase==='done'?'已入库':'已提交 · '+r.phase;
  }catch(e){alert(e.message)}
  finally{
    if(button.textContent==='发送中…'){button.textContent=old;button.disabled=false}
    busy=false;
  }
}
function action(src,item,label){
  const b=make('button',label);
  b.type='button';b.className='button is-small is-primary';
  b.style.cssText='margin: 3px 5px;flex-shrink:0';
  b.onclick=e=>{e.preventDefault();e.stopPropagation();return send(e,b,src,item)};
  buttons.add(b);
  return b;
}
function manual(){
  const added=new WeakMap();
  function sync(){
    for(const a of document.querySelectorAll('.magnet-links a[href^="magnet:"]')){
      const magnet=a.href;
      if(!/[?&]xt=urn:btih:([0-9a-f]{40}|[a-z2-7]{32})(?:&|$)/i.test(magnet))continue;
      const prev=added.get(a);
      if(prev?.magnet===magnet&&prev.btn.isConnected)continue;
      if(prev){prev.btn.remove();buttons.delete(prev.btn)}
      const btn=action('JavDB',{magnet},'发送到 NAS');
      btn.title='仅发送本行磁力';
      const host=a.closest('.magnet-name')||a;
      host.after(btn);
      added.set(a,{btn,magnet});
    }
  }
  sync();
  observer=new MutationObserver(sync);
  observer.observe(document.querySelector('.video-detail')||document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['href']});
}
async function inspect(force=false){
  refresh.disabled=true;
  observer?.disconnect();
  for(const b of buttons)b.remove();
  buttons.clear();
  library.textContent='Emby：查询中…';ltx.textContent='LTX：查询中…';
  const emby=(GM_getValue('token')?api('/status',{code,refresh:force}):Promise.reject(Error('未配对')))
    .then(r=>{
      library.textContent='Emby：'+(r.count?r.versions.join(' + '):r.ltx?'LTX 已写入，待索引':'未入库');
      return r;
    }).catch(e=>{library.textContent='Emby：'+e.message;return null});
  const source=lookup(code,force).catch(()=>({error:'无法访问 LTX'})).then(hit=>{
    ltx.textContent=hit.rows?'LTX：有资源（'+hit.rows.length+'）':hit.error;
    if(!hit.rows?.length)manual();
    return hit;
  });
  const [info,hit]=await Promise.all([emby,source]);
  if(hit.rows?.length){
    if(!info?.ltx)hit.rows.forEach((item,i)=>{
      const b=action('LTX',item,'发送 LTX 版本到 NAS'+(hit.rows.length>1?' · '+(i+1):''));
      b.title=item.label;actions.append(b);
    });
  }
  refresh.disabled=false;
}
refresh.onclick=e=>{if(e.isTrusted&&!busy&&!refresh.disabled)return inspect(true)};
await inspect();
})();
