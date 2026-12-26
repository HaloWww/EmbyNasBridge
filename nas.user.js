// ==UserScript==
// @name         Emby NAS Bridge
// @version      0.3.0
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
  for(let i=0;i<30;i++){
    await sleep(500);
    if(location.pathname!='/movie/'+req.code) return;
    const page=document.querySelector('main')||document.body;
    const title=[document.title,...Array.from(page.querySelectorAll('h1,h2'),x=>x.innerText)].join(' ').toUpperCase();
    if(/404 NOT FOUND|影片不存在|未找到影片/.test(title)){result={error:'没有对应 LTX 影片'};break;}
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
    timeout:90000,headers:{Authorization:'Bearer '+GM_getValue('token'),'Content-Type':'application/json'},
    data:JSON.stringify(data),onload:r=>{
      try{const v=JSON.parse(r.responseText);if(v.error)reject(Error(v.error));else resolve(v)}
      catch{reject(Error('NAS HTTP '+r.status))}
    },onerror:()=>reject(Error('无法连接 NAS')),ontimeout:()=>reject(Error('请求超时，请查看任务'))
  }));
}
GM_registerMenuCommand('任务状态 / 重试',async()=>{
  try{
    const rows=await api('/tasks',{});
    const i=prompt(rows.slice(0,20).map((t,i)=>(i+1)+' '+t.code+' '+t.src+' '+t.phase+' '+t.error).join('\n')+'\n输入失败任务序号重试，或取消');
    if(i&&rows[i-1]?.error)await api('/retry',{h:rows[i-1].h});
  }catch(e){alert(e.message)}
});
async function lookup(code){
  const id=crypto.randomUUID(),key='lookup:'+id;
  GM_setValue(key,{code,expires:Date.now()+25000});
  let tab;
  try{
    tab=GM_openInTab('https://ltxlib.dpdns.org/movie/'+code+'#bridge='+id,{active:false,insert:true});
    for(let i=0;i<100;i++){
      await sleep(250);
      const val=GM_getValue(key);
      if(val?.result)return val.result;
    }
    return {error:'LTX 查询超时，不代表没有版本'};
  }finally{GM_deleteValue(key);tab?.close()}
}
const field=document.querySelector('.video-meta-panel .first-block .value');
if(!field)return;
const btn=document.createElement('button');
btn.type='button';btn.textContent='发送到 NAS';btn.className='button is-small is-primary';
btn.title='Shift + 点击：检查两站和 NAS，不下载';
field.after(btn);
btn.onclick=async event=>{
  if(!event.isTrusted||btn.disabled)return;
  btn.disabled=true;btn.textContent='查询 LTX…';
  try{
    if(!GM_getValue('token'))throw Error('请先在油猴菜单设置 NAS 接口');
    const code=field.innerText.trim().toUpperCase();
    if(!/^[A-Z0-9]{2,18}(-[A-Z0-9]{1,12}){1,3}$/.test(code))throw Error('无法识别番号');
    const hit=await lookup(code);
    if(event.shiftKey){
      const tasks=await api('/tasks',{});
      if(!Array.isArray(tasks))throw Error('NAS 返回格式错误');
      alert(code+' · NAS 在线 · JavDB '+links(document.querySelector('.magnet-links')||document).length+
        ' 条 · '+(hit.rows?'LTX 磁力 '+hit.rows.length+' 条':hit.error)+' · 未提交');
      return;
    }
    const src=hit.rows?'LTX':'JavDB', rows=hit.rows||links(document.querySelector('.magnet-links')||document);
    if(!rows.length)throw Error((hit.error||'')+'；本页无可选磁力');
    let item=rows[0];
    if(!hit.rows||rows.length>1){
      const i=prompt((hit.error||'多个 LTX 版本')+'\n'+code+' 选择 '+src+' 序号：\n'+rows.map((r,i)=>(i+1)+'. '+r.label).join('\n'));
      if(!i||!rows[i-1])return;
      item=rows[i-1];
    }
    const p={code,src,magnet:item.magnet};
    let r=await api('/add',p);
    if(r.conflict){
      const upgrade=r.upgrade&&src==='LTX';
      const mode=prompt(code+' 已存在\n'+r.hits.map(x=>x.name).join('\n')+'\n输入 1 独立保留新版'+(upgrade?'，2 升级并备份旧版':'')+'，取消则跳过');
      if(mode!=='1'&&!(upgrade&&mode==='2'))return;
      r=await api('/add',{...p,mode:mode==='1'?'version':'upgrade'});
    }
    alert(code+' · '+src+' · '+(r.error||r.phase));
  }catch(e){alert(e.message)}
  finally{btn.disabled=false;btn.textContent='发送到 NAS'}
};
})();
