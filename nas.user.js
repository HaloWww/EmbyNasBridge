// ==UserScript==
// @name         Emby NAS Bridge
// @version      0.7.34
// @match        https://javdb.com/v/*
// @match        https://ltxlib.dpdns.org/movie/*
// @grant        unsafeWindow
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM_deleteValue
// @grant        GM_addValueChangeListener
// @grant        GM_registerMenuCommand
// @grant        GM_xmlhttpRequest
// @grant        GM_openInTab
// @connect      192.168.8.10
// @connect      localhost
// @connect      ltxlib.dpdns.org
// @noframes
// @run-at       document-start
// ==/UserScript==
(async function(){
'use strict';
// Capture the request before client-side routing can rewrite the fragment.
const initialHash=location.hash;
if(document.readyState==='loading')
  await new Promise(resolve=>document.addEventListener('DOMContentLoaded',resolve,{once:true}));
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
let readingMovie=false;
function ed2k(raw,match){
  if(typeof raw!=='string'||raw.length>4096)return;
  try{
    // A whole encoded URI and an encoded filename are separate layers.
    let uri=raw.trim();
    if(/^ed2k(?:%3a%2f%2f|:\/\/)%7cfile%7c/i.test(uri))uri=decodeURIComponent(uri);
    // Accept a single optional AICH field. Forward the canonical ED2K URI
    // used by Thunder, retaining the original file hash and exact byte count.
    const m=uri.match(/^ed2k:\/\/\|file\|([^|]+)\|([1-9]\d{0,15})\|([a-f0-9]{32})\|(?:h=[a-z2-7]{32}\|)?\/$/i);
    if(!m||Number(m[2])>=120*2**30)return;
    let name=decodeURIComponent(m[1]);
    if(/[\u0000-\u001f\u007f"<>|:*/?\\]|%[a-f0-9]{2}/i.test(name)||!match.test(name))return;
    // Move only a standalone trailing label; never truncate arbitrary suffixes.
    const video=name.match(/^(.+?)(\.(?:mp4|mkv|mov|avi|m4v|ts|wmv|webm|iso|m2ts|mts|vob|flv|rmvb|mpg|mpeg|3gp|asf|m2v|divx|ogv|mxf))([ \u00a0\u3000]+LTX)?$/i);
    if(!video)return;
    if(video[3])name=video[1]+(/(?:^|[-_. ])LTX$/i.test(video[1])?'':'-LTX')+video[2];
    if(name.startsWith('.')||new TextEncoder().encode(name).length>240)return;
    return 'ed2k://|file|'+encodeURIComponent(name)+'|'+m[2]+'|'+m[3]+'|/';
  }catch{return}
}
function codeMatch(code){
  const base=bridgeCode(code),alias=ltxCode(base);
  const series=/^([A-Z]{2,12})-(\d{2,5})$/.exec(base);
  if(series){
    const [,studio,num]=series;
    const prefix=alias===base?'':'(?:'+alias.slice(0,-base.length)+')?';
    // Compact catalog filenames attach the HHB edition to a five-digit serial.
    const serial='(?:[-_. ]*0*'+num.replace(/^0+(?=\d)/,'')+'|'+num.padStart(5,'0')+'hhb)';
    return new RegExp('(^|[^A-Z0-9])'+prefix+studio+serial+'(?![A-Z0-9])','i');
  }
  const fc2=/^FC2-(?:PPV-)?(\d{5,9})$/.exec(code);
  const serial=/^([A-Z0-9]*[A-Z][A-Z0-9]*)-(\d{2,6})$/.exec(code);
  const pattern=fc2?'FC2[-_. ]*(?:PPV[-_. ]*)?'+fc2[1]:
    serial?serial[1]+'[-_. ]*0*'+serial[2].replace(/^0+(?=\d)/,''):code.replace(/-/g,'[-_. ]*');
  return new RegExp('(^|[^A-Z0-9])'+pattern+'(?![A-Z0-9])','i');
}
// Scope inferred aliases to this document. Never learn a global studio mapping.
let pageAlias;
function ltxCode(code){
  if(pageAlias&&code===pageAlias.base)return pageAlias.full;
  return String(code).replace(/^ENE-(\d{3})$/,'550ENE-$1').replace(/^JAC-(\d{3})$/,'390JAC-$1');
}
function bridgeCode(code){
  if(pageAlias&&code===pageAlias.full)return pageAlias.base;
  return String(code).replace(/^550ENE-(\d{3})$/,'ENE-$1').replace(/^390JAC-(\d{3})$/,'JAC-$1');
}
function inferAlias(base,anchors){
  if(!/^[A-Z]{2,12}-\d{2,6}$/.test(base)||/^(ENE|JAC)-/.test(base))return;
  const found=new Set();
  const pattern=new RegExp('(?:^|[^A-Z0-9])([1-9][0-9]{1,3})'+base.replace('-','[-_ ]')+'(?![A-Z0-9])','i');
  for(const row of anchors){
    const label=row.querySelector?.('.name')?.textContent||row.innerText||'';
    const prefix=pattern.exec(label)?.[1];
    if(!prefix)continue;
    const raw=row.getAttribute?.('href')||row.href||'';
    const match=codeMatch(prefix+base);
    if(ed2k(raw,match)||(/^magnet:\?/i.test(raw)&&new URL(raw).searchParams.has('dn')&&magnetId(raw,match)))
      found.add(prefix+base);
  }
  if(found.size===1)return {base,full:[...found][0]};
}
function magnetId(raw,match,label){
  if(!/^magnet:\?/i.test(raw))return;
  const params=new URL(raw).searchParams;
  const ids=params.getAll('xt').filter(v=>/^urn:btih:/i.test(v));
  const names=params.getAll('dn').filter(Boolean);
  if(ids.length!==1||!/^urn:btih:([a-f0-9]{40}|[a-z2-7]{32})$/i.test(ids[0]))return;
  if(match&&!(names.length?names.every(n=>match.test(n)):match.test(label||'')))return;
  return ids[0].slice(9);
}
function namedMagnet(raw,match,label){
  const id=magnetId(raw,match,label);
  if(id)return 'magnet:?xt=urn:btih:'+id;
}
// The NAS identifies an ED2K file by hash and size, even if two controls name it differently.
function fileKey(uri){
  const [,,,size,hash]=uri.split('|');
  return hash.toLowerCase()+':'+size;
}
// Match Bridge.download_link and infohash without sending private URLs back to the page.
function sameDownload(swap,item){
  if(!swap||!item)return false;
  if(item.uri){
    const key=fileKey(item.uri);
    swap.identities??=new Map();
    if(!swap.identities.has(key)){
      const match=(async()=>{
        try{
          const bytes=new TextEncoder().encode('ed2k:'+key);
          const digest=await crypto.subtle.digest('SHA-256',bytes);
          return Array.from(new Uint8Array(digest,0,20),x=>x.toString(16).padStart(2,'0')).join('')===swap.h;
        }catch{return false} // The server still checks identity without Web Crypto.
      })();
      swap.identities.set(key,match);
    }
    return swap.identities.get(key);
  }
  const id=item.magnet&&magnetId(item.magnet);
  if(!id)return false;
  if(id.length===40)return id.toLowerCase()===swap.h;
  // A 32-character base32 BTIH is another spelling of the same 20 bytes.
  let bits=0,value=0,hex='';
  for(const ch of id.toUpperCase()){
    value=(value<<5)|'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'.indexOf(ch);
    bits+=5;
    if(bits>=8){
      bits-=8;
      hex+=((value>>>bits)&255).toString(16).padStart(2,'0');
    }
  }
  return hex===swap.h;
}
function addFile(files,uri){
  if(!uri)return;
  const key=fileKey(uri);
  if(!files.has(key))files.set(key,{uri,label:decodeURIComponent(uri.split('|')[2])});
}
function edFiles(root,match){
  const files=new Map();
  const selector='a[href^="ed2k:" i],a[href^="ed2k%3a" i],[data-ed2k],[data-clipboard-text^="ed2k" i],'+
    '.resource-acts [data-url],.resource-acts [data-link],.resource-acts [data-copy],.resource-acts textarea';
  for(const node of root.querySelectorAll(selector)){
    const data=node.dataset||{};
    for(const raw of [data.ed2k,data.clipboardText,node.getAttribute?.('href'),data.url,data.link,data.copy,node.value])
      addFile(files,ed2k(raw,match));
  }
  return files;
}
function links(root) {
  const seen=new Map();
  for(const a of root.querySelectorAll('a[href^="magnet:"], [data-magnet], [data-clipboard-text^="magnet:"]')){
    const magnet=a.dataset.magnet||a.dataset.clipboardText||a.href;
    const key=magnetId(magnet);
    if(key) seen.set(key.toLowerCase(),{magnet,label:((a.closest('.item, tr, li')||a).textContent||a.innerText||'').trim().replace(/\s+/g,' ').slice(0,135)+' · '+key.slice(0,8)});
  }
  return [...seen.values()];
}
// Capture only the site's selected copy operation. Never read the OS clipboard.
// LTXLib can pass a pending text/plain Blob to write() before the link exists.
async function buttonMagnet(button,match,wait=4500,detailCode,temporary=false,diagnostic={}){
  let finish,timer,settled=false,clicking=true,waitingBlob=false;
  const ready=new Promise(resolve=>{finish=resolve});
  const restore=[];
  function validate(raw,context){
    // Keep only a reason, never the contents of a rejected copy.
    let mismatch=false;
    const checked={test(name){
      const ok=match.test(name);
      if(!ok)mismatch=true;
      return ok;
    }};
    const value=ed2k(raw,checked)||namedMagnet(raw,checked,context);
    if(!value)diagnostic.error=mismatch?'文件名与当前番号不符，未通过核对':'复制结果的链接格式或文件名未通过核对';
    return value;
  }
  function receive(text){
    if(typeof text!=='string'||settled||waitingBlob)return false;
    const raw=text.trim();
    if(!/^(?:ed2k(?::|%3a)|magnet:\?)/i.test(raw))return false;
    // A temporary detail tab can finish its dedicated copy asynchronously.
    // In a user-owned tab an unrelated later write must not inherit the code.
    const context=(clicking||temporary)&&detailCode||button.title;
    const value=validate(raw,context);
    // Never forward a failed automatic copy from our temporary tab to the OS.
    // In a user's own tab, an unrelated async write still belongs to the user.
    if(!value&&!clicking&&!temporary)return false;
    settled=true;
    finish(value);
    return true;
  }
  function intercept(clip,key,handler){
    try{
      if(typeof clip?.[key]!=='function')return;
      const old=Object.getOwnPropertyDescriptor(clip,key);
      const write=clip[key].bind(clip);
      const hook=value=>handler(value,write);
      Object.defineProperty(clip,key,{configurable:true,value:hook});
      restore.push(()=>{
        if(clip[key]!==hook)return;
        if(old)Object.defineProperty(clip,key,old);
        else delete clip[key];
      });
    }catch{ /* The site also supports textarea copy. */ }
  }
  const onCopy=e=>{
    const el=document.activeElement;
    if(el?.tagName==='TEXTAREA'&&receive(el.value))e.preventDefault();
  };
  try{
    let clip;
    try{clip=unsafeWindow.navigator.clipboard}catch{}
    intercept(clip,'writeText',(text,write)=>receive(text)?Promise.resolve():write(text));
    intercept(clip,'write',async(items,write)=>{
      // Only inspect the single plain-text item created in this click, not
      // unrelated clipboard calls made while the Blob is being resolved.
      const item=items?.length===1&&items[0];
      if((!clicking&&!temporary)||settled||waitingBlob||item?.types?.length!==1||item.types[0]!=='text/plain')return write(items);
      waitingBlob=true;
      try{
        const blob=await item.getType('text/plain');
        const text=(await blob.text()).trim();
        if(!settled){
          settled=true;
          finish(validate(text,detailCode||button.title));
        }
      }finally{waitingBlob=false}
    });
    document.addEventListener('copy',onCopy,true);
    try{button.click()}finally{clicking=false}
    // Only a dedicated temporary tab may wait for a delayed clipboard call.
    timer=setTimeout(()=>{
      diagnostic.error||=waitingBlob?'复制按钮正在加载链接，等待超时':'复制按钮未返回链接，请重试';
      finish();
    },waitingBlob||temporary?wait:Math.min(wait,5000));
    return await ready;
  }finally{
    settled=true;
    clearTimeout(timer);
    document.removeEventListener('copy',onCopy,true);
    for(const reset of restore)reset();
  }
}
if(location.hostname==='ltxlib.dpdns.org'){
  async function answer(id){
    if(readingMovie||typeof id!=='string'||!/^[0-9a-f-]{36}$/.test(id))return;
    const key='lookup:'+id,req=GM_getValue(key);
    if(!req||req.accepted||req.result||!(req.expires>Date.now())||
       location.pathname!=='/movie/'+req.code)return;
    readingMovie=true;
    try{
      GM_setValue(key,{...req,accepted:true});
      const result=await readMovie(key,req).catch(()=>({error:'LTXLib 详情页读取失败，请重新核对'}));
      if(result&&GM_getValue(key)&&req.expires>Date.now()&&location.pathname==='/movie/'+req.code)
        GM_setValue(key,{...req,result:attachInfo(result,pageInfo(document,req.code,'ltx'))});
    }finally{readingMovie=false}
  }
  const id=initialHash.match(/^#bridge=([0-9a-f-]{36})$/)?.[1];
  if(id){await answer(id);return}
  else if(typeof GM_addValueChangeListener==='function'){
    GM_addValueChangeListener('ltx:request',(_key,_old,id,remote)=>{
      if(remote)answer(id).catch(()=>{});
    });
  }
  if(!/^\/movie\/[A-Z0-9]{2,18}(-[A-Z0-9]{1,12}){1,3}$/.test(location.pathname)||!document.createElement)return;
}
const onLtx=location.hostname==='ltxlib.dpdns.org';
function copyCaption(button){
  const label=[button.innerText||button.textContent,button.title,button.getAttribute?.('aria-label')].filter(Boolean).join(' ');
  if(button.form||button.closest?.('a[href]')||/下载|下載|迅雷|download|打开|開啟|open\b/i.test(label))return '';
  return /复制|複製|copy/i.test(label)?label:'';
}
async function readMovie(key,req){
  const temporary=initialHash==='#bridge='+key.slice('lookup:'.length);
  let result={error:'LTXLib 详情页未出现同番号的复制按钮或链接'};
  // Background timers may fire only once per second. Wake on hydration and
  // leave time for the opener to receive a diagnostic before closing the tab.
  const deadline=Math.min(req.expires-1800,Date.now()+8500);
  for(let i=0;i<90&&Date.now()<deadline;i++){
    if(i)await new Promise(resolve=>{
      let observer;
      const done=()=>{clearTimeout(timer);observer?.disconnect();resolve()};
      const timer=setTimeout(done,250);
      if(typeof MutationObserver==='function'&&document.body){
        observer=new MutationObserver(done);
        observer.observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['title','disabled','data-ed2k','href']});
      }
    });
    if(!GM_getValue(key))return;
    if(location.pathname!='/movie/'+req.code) return;
    const page=document.querySelector('main')||document.body;
    const title=[document.title,...Array.from(page.querySelectorAll('h1,h2'),x=>x.innerText)].join(' ').toUpperCase();
    const text=(page.innerText||'')+' '+(document.body?.innerText||'');
    const hint=title+' '+text.slice(0,300);
    const missing=(title+' '+text).normalize('NFKC').replace(/\s+/g,'').toUpperCase();
    if(/Backend\.max_conn reached|\b(?:Error |HTTP )?503\b.*(?:Service Unavailable|Backend)/i.test(hint)){
      result={error:'LTXLib 暂时不可用（503），请稍后重试'};break;
    }
    if(missing.includes('未找到与「'+req.code+'」匹配的作品')){
      result={missing:true,error:'LTX：没有对应资源'};break;
    }
    if(/403 FORBIDDEN|ACCESS DENIED|JUST A MOMENT|访问受限|请先登录|请验证您是真人/i.test(hint)){result={error:'LTX：访问受限'};break;}
    if(/404 NOT FOUND|影片不存在|未找到影片|找不到该影片|没有找到相关影片|暂无资源|未找到相关资源/i.test(hint)){result={missing:true,error:'LTX：没有对应资源'};break;}

    const codePattern=codeMatch(req.code);
    const files=edFiles(page,codePattern);
    if(files.size)return {rows:[...files.values()]};
    // The detail action may have no filename at all (IPX-177). Related cards
    // use a different button class and must never inherit the page's code.
    const detail=b=>b.matches?.('.resource-acts button.res-btn.copy-btn')&&
      codePattern.test(document.title)&&location.pathname==='/movie/'+req.code;
    const copies=[...page.querySelectorAll('.resource-acts button.copy-btn,button.copy-btn[title]')]
      .filter(b=>{
        if(b.matches&&!detail(b)&&!codePattern.test(b.title||''))return false;
        // Only a dedicated copy control, never a protocol/download or form action.
        const caption=copyCaption(b);
        if(b.disabled||!caption)return false;
        const named=codePattern.test(caption);
        const link=/磁力|magnet|ed2k|电驴|電驢/i.test(caption);
        return (named&&(link||/\.(?:mp4|mkv|mov|avi|m4v|ts|wmv|webm|iso|m2ts|mts|vob|flv|rmvb|mpg|mpeg|3gp|asf|m2v|divx|ogv|mxf)\b/i.test(caption)))||
          (link&&codePattern.test(title)&&!/[a-z]{2,18}[-_ ]?\d{2,}/i.test(caption));
      });
    if(!copies.length&&!files.size&&!codePattern.test(title))continue;
    const diagnostic={};
    if(copies.length){
      const found=new Map();
      for(const button of copies){
        if(location.pathname!='/movie/'+req.code||!GM_getValue(key)||Date.now()>req.expires)return;
        try{
          const context=detail(button)?req.code:undefined;
          const budget=Math.min(copies.length===1?12000:5000,req.expires-Date.now()-1800);
          if(budget<=0)break;
          const magnet=await buttonMagnet(button,codePattern,budget,context,temporary,diagnostic);
          if(magnet?.startsWith('ed2k:'))addFile(files,magnet);
          // buttonMagnet already checked the original dn before stripping URL parameters.
          else if(magnet)found.set(magnet.toLowerCase(),{magnet,label:(codePattern.test(button.title)?button.title:req.code)+' · '+magnet.slice(-8)});
        }catch{ /* Only consider other verified LTXLib links. */ }
      }
      if(found.size){result={rows:[...found.values()]};break;}
    }
    const rows=links(page);
    if(rows.length){
      const exact=rows.filter(x=>namedMagnet(x.magnet,codePattern,x.label));
      if(exact.length){result={rows:exact};break;}
    }
    if(files.size){result={rows:[...files.values()]};break;}
    if(copies.length){result={error:'LTXLib '+(diagnostic.error||'复制按钮调用失败，请重试')};break;}
    if(rows.length)result={error:'LTXLib 未能核对链接和番号'};
  }
  return result;
}
function nasUrl(value){
  // A missing base URL must never turn an authenticated request into a relative JavDB URL.
  if(!/^https?:\/\/[\w.-]+(:\d+)?\/?$/i.test(value))return;
  try{
    const u=new URL(value);
    if(!/(^|\.)(javdb\.com|ltxlib\.dpdns\.org)\.*$/i.test(u.hostname))return u.origin;
  }catch{}
}
function connection(){
  return {url:nasUrl(GM_getValue('url')),token:GM_getValue('token')};
}
GM_registerMenuCommand('设置 NAS 接口',()=>{
  const value=prompt('服务地址（换域名时同步修改 @connect）',GM_getValue('url','http://192.168.8.10:8765'))?.trim();
  if(!value)return;
  const url=nasUrl(value);
  if(!url)return alert('请填写 NAS 服务地址，例如 http://192.168.8.10:8765');
  const token=prompt('独立服务令牌，不是 Emby 密钥')?.trim();
  if(!token)return;
  if(!/^\S{32,}$/.test(token))return alert('令牌至少 32 个字符，不能含空格');
  GM_setValue('url',url);GM_setValue('token',token);
  alert('已保存，请点击“重新检查”更新当前页面');
});
async function api(path,data,target){
  const {url,token}=connection();
  if(!url||typeof token!=='string'||!/^\S{32,}$/.test(token))throw Error('请先在油猴菜单中设置 NAS 接口');
  if(target&&(target.url!==url||target.token!==token))throw Error('NAS 接口已变更，请重新检查');
  const read=path==='/status'||path==='/tasks';
  return new Promise((resolve,reject)=>GM_xmlhttpRequest({
    method:'POST',url:url+path,anonymous:true,redirect:'error',
    timeout:read?10000:90000,headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},
    data:JSON.stringify(data),onload:r=>{
      if(r.status===401||r.status===403)return reject(Error('NAS 未授权，请核对令牌'));
      try{
        const v=JSON.parse(r.responseText);
        if(!(r.status>=200&&r.status<300)){
          const err=Error(v.error||'NAS HTTP '+r.status);
          // These responses come from pre-commit guards. Never replay an ambiguous POST.
          err.switchBusy=r.status===400&&path==='/add'&&!!data.replace&&
            ['正在处理文件，请稍后重试','正在执行其他操作，请重试','正在核对其他暂停操作'].includes(v.error);
          return reject(err);
        }
        // A duplicate /add can return an existing task, including its last error.
        if(v.error&&!(path==='/add'&&v.h&&v.phase))return reject(Error(v.error));
        resolve(v);
      }
      catch{reject(Error('NAS HTTP '+r.status))}
    },onerror:()=>reject(Error('无法连接 NAS')),
    onabort:()=>reject(Error(read?'查询已中断，请重试':'请求中断，请先核对中转面板')),
    ontimeout:()=>reject(Error(read?'查询超时，请重试':'请求超时，请先核对中转面板'))
  }));
}
GM_registerMenuCommand('任务状态 / 重试',async()=>{
  try{
    const target=connection();
    let page=0;
    for(;;){
      const view=await api('/tasks',{view:'queue',page},target);
      if(Array.isArray(view))return alert('NAS 版本尚不支持完整任务列表。请到中转面板查看全部任务；最近 100 条不能代表全库。');
      if(view.scope!=='bridge_all'||!Array.isArray(view.rows))throw Error('任务列表响应无效');
      if(!view.total)return alert('暂无任务');
      const terminal=t=>['done','cancelled','skipped'].includes(t.phase);
      const label=t=>!t.error?'':(terminal(t)?' · 历史错误：':' · 当前错误：')+t.error;
      const n=Math.max(1,Math.ceil(view.total/20));page=view.page;
      const answer=prompt('Bridge 全部任务 '+view.total+' · 当前错误 '+view.activeErrors+' · 终态曾报错 '+view.terminalWithError+' · 第 '+(page+1)+'/'+n+' 页\n'+
        view.rows.map((t,i)=>(i+1)+' '+t.code+' '+t.src+' '+phaseText(t.phase)+label(t)).join('\n')+'\nN 下一页 / P 上一页；输入当前错误的序号重试，或取消');
      if(answer==null||!answer.trim())return;
      if(/^n$/i.test(answer.trim())&&page+1<n){page++;continue}
      if(/^p$/i.test(answer.trim())&&page>0){page--;continue}
      if(!/^[1-9]\d?$/.test(answer.trim()))return;
      const t=view.rows[Number(answer.trim())-1];
      if(!t||!t.error||terminal(t))return;
      const r=await api('/retry',{h:t.h},target);
      return alert(r.retried?'已提交重试，请查看最新状态':'未重试：任务状态已改变');
    }
  }catch(e){alert(e.message)}
});
const cacheKey=code=>'ltxlib:0719:'+code;
// Read only complete URI literals. Never evaluate a remote script or fetch its dependencies.
function embeddedFiles(text,match,files){
  if(!text||text.length>4000000||!/ed2k/i.test(text))return;
  const source=text.replace(/\\u(002f|003a|007c|0020|0025|002b|002e|002d)/gi,(_,h)=>String.fromCharCode(parseInt(h,16)))
    .replace(/\\\//g,'/');
  for(const token of source.matchAll(/ed2k(?:[:]|%3a)(?:\/|%2f){2}(?:\||%7c)file(?:\||%7c)[^<>"\r\n]{1,4096}?(?:\||%7c)\d{1,16}(?:\||%7c)[a-f0-9]{32}(?:\||%7c)(?:h(?:=|%3d)[a-z2-7]{32}(?:\||%7c))?(?:\/|%2f)(?=$|[\s"'`,;)\]}<])/gi)){
    const uri=ed2k(token[0],match);
    addFile(files,uri);
  }
}
// LTXLib embeds initial movie records as JSON, sometimes with pending links.
// Bind a hash-only magnet to a matching item, never to an adjacent search hit.
// Copy a small, code-bound set of public fields. Never send HTML, scripts,
// comments, download URLs, cookies or account information with the metadata.
function ltxSubtitle(root,code,item){
  // Only movie-level links, never links in comments or related cards.
  const block=root.querySelector?.('.detail-hero');
  const links=Array.from(block?.querySelectorAll?.('a[href*="subtitlecat.com/subs/"]')||[],a=>a.getAttribute('href'));
  for(const data of [item,item?.metadata,item?.meta,item?.movie]){
    if(data)for(const key of ['subtitleUrl','subtitle_url','subtitle','subtitleLink','subtitles']){
      const v=data[key];
      for(const x of Array.isArray(v)?v.slice(0,8):[v])links.push(typeof x==='string'?x:x?.url||x?.link);
    }
  }
  const id=s=>s.toUpperCase().replace(/[-_. ]/g,'').replace(/^FC2PPV/,'FC2');
  for(const value of links){
    if(typeof value!=='string'||value.length>400)continue;
    const m=value.match(/^https:\/\/(?:www\.)?subtitlecat\.com\/subs\/\d{1,10}\/([a-z0-9_.@~() %\[\]-]+)-(zh-CN|zh-TW|zh-Hans|zh-Hant|zh|en|ja)\.srt$/i);
    if(!m)continue;
    let stem;
    try{stem=decodeURIComponent(m[1])}catch{continue}
    if(!/^[a-z0-9_.@~() \[\]-]+$/i.test(stem)||stem.includes('..'))continue;
    stem=stem.replace(/^(?:[a-z]+(?: [a-z]+){1,4} ~ |[0-9]+\.com@)/i,'')
      .replace(/(?:[ ._-]+(?:v\d{1,2}|ch|zh|\[zh\]|fixed|azer|whisper(?:jav)?|ja|u|\(extract from english\)))+$/i,'');
    if(id(stem)===id(code)||(id(bridgeCode(code))===id(stem)||id(ltxCode(code))===id(stem)))return value;
  }
}
function pageInfo(root,code,source,record=null,linkedData){
  try{
    if(!root||!code)return;
    const ltx=source==='ltx',match=codeMatch(code);
    const clean=(v,max=240)=>{
      if(typeof v!=='string')return '';
      const s=v.normalize('NFKC').replace(/\s+/g,' ').trim();
      return !s||/(?:https?:|ed2k:|magnet:|<[^>]+>)/i.test(s)?'':s.slice(0,max).replace(/[\uD800-\uDBFF]$/,'');
    };
    const list=v=>[...new Set((Array.isArray(v)?v:typeof v==='string'?v.split(/[,，、|/]/):[v])
      .map(x=>clean(typeof x==='string'?x:x?.name,80)).filter(Boolean))].slice(0,20);
    const q=s=>root.querySelector?.(s);
    const txt=n=>n?.innerText||n?.textContent||'';
    const meta=name=>q('meta[property="'+name+'"],meta[name="'+name+'"]')?.getAttribute?.('content');
    const id=v=>String(v||'').normalize('NFKC').trim().toUpperCase().replace(/[-_ .]/g,'').replace(/^FC2PPV/,'FC2');
    let item=record;
    if(ltx&&!item){
      const init=q('script#__LTX_INIT__')?.textContent;
      if(init&&init.length<4000000)try{
        const data=JSON.parse(init);
        if(!data.code||id(data.code)===id(code))item=(data.firstPage?.items||data.items)?.find?.(x=>id(x?.code)===id(code));
      }catch{}
    }
    if(item&&id(item.code)!==id(code))return;
    const structured=item?.metadata||item?.meta||item?.movie||{};
    if(structured.code&&id(structured.code)!==id(code))return;
    const panel=q('.video-meta-panel');
    const heading=ltx?Array.from(root.querySelectorAll?.('main h1, main h2, .movie-title, h1, .detail-title')||[],txt).find(s=>match.test(s)):
      txt(q('h2.title .current-title')||q('h2.title, .video-detail .title, h1.title'));
    const pageTitle=meta('og:title')||txt(q('title'))||root.title;
    if(ltx&&!item&&!match.test(heading)&&!match.test(pageTitle))return;
    if(!ltx&&id(txt(panel?.querySelector?.('.first-block .value')))!==id(code))return;
    let ld={};
    for(const script of linkedData||root.querySelectorAll?.('script[type="application/ld+json"]')||[]){
      if(!script.textContent||script.textContent.length>200000)continue;
      try{
        const data=JSON.parse(script.textContent);
        const entries=Array.isArray(data)?data:(data?.['@graph']||[data]);
        const entry=entries.find(o=>['VideoObject','Movie'].includes(o?.['@type'])&&
          (match.test(o.name)||id(o.identifier)===id(code)));
        if(entry){ld=entry;break}
      }catch{}
    }
    const fields=Object.create(null);
    for(const row of panel?.querySelectorAll?.('.panel-block')||[]){
      const key=clean(txt(row.querySelector?.('strong'))).replace(/[:：\s]/g,'').toLowerCase();
      const value=row.querySelector?.('.value');
      if(!key||!value)continue;
      fields[key]={text:txt(value),names:Array.from(value.querySelectorAll?.('a')||[],n=>txt(n))};
    }
    const field=(...keys)=>keys.map(k=>fields[k]).find(Boolean)||{};
    const value=(...keys)=>keys.flatMap(k=>[structured[k],item?.[k]]).find(v=>v&&(!Array.isArray(v)||v.length));
    const names=(v,f)=>list(v||(f.names?.length?f.names:f.text));
    const single=(v,f)=>list(v)[0]||clean(f.names?.[0]||f.text,100);
    const result={code};
    if(ltx)result.subtitle=ltxSubtitle(root,code,item);
    for(const candidate of [value('title','movieTitle','originalTitle','titleJa'),heading,ld.name,
      match.test(pageTitle)?pageTitle:null,value('name')]){
      const title=clean(candidate,480).replace(/\s*[-|｜]\s*(?:JavDB|LTX(?:Lib)?)\b.*$/i,'')
        .replace(match,' ').trim().replace(/^[-:·|｜\s]+/,'');
      if(title&&!/^(?:JavDB|LTX(?:Lib)?|详情|影片详情|加载中|复制磁力|磁力链接|资源详情|无码破解|破解版)$|\.(?:mkv|mp4|avi|ts|wmv|zip|torrent)(?:\s+LTX)?$/i.test(title)){
        result.title=title;break;
      }
    }
    result.actors=names(value('actors','actresses','cast','actor','stars')||ld.actor,field('演員','演员','出演者','actor','cast'));
    result.genres=names(value('genres','tags','categories','genre')||ld.genre,field('類別','类别','ジャンル','genre','category'));
    result.maker=single(value('maker','studio','producer'),field('片商','製作商','メーカー','maker','studio'));
    result.label=single(value('label'),field('發行','发行','レーベル','label'));
    result.series=single(value('series'),field('系列','シリーズ','series'));
    result.director=single(value('director','directors')||ld.director,field('導演','导演','監督','director'));
    result.plot=clean(value('plot','description','summary','intro')||txt(q('.video-description, .movie-description, .plot, #description'))||
      ld.description||meta('description')||meta('og:description'),1200);
    const date=String(value('releaseDate','release_date','date','releasedAt')||field('日期','發行日期','发行日期','発売日','date').text||ld.datePublished||'').match(/((?:19|20)\d\d)[-/.年](\d{1,2})[-/.月](\d{1,2})/);
    if(date)result.date=date[1]+'-'+date[2].padStart(2,'0')+'-'+date[3].padStart(2,'0');
    const time=String(value('runtime','duration','durationMinutes')||field('時長','时长','収録時間','runtime','duration').text||'').match(/^(\d{1,4})(?:\s*(?:分|min)|$)/i);
    if(time&&Number(time[1])>0&&Number(time[1])<=1440)result.runtime=Number(time[1]);
    const cover=q(ltx?'.movie-cover img, img.movie-cover, .detail-cover img, img.cover, .movie-poster img, img.poster':'img.video-cover, .column-video-cover img, a.bigImage img');
    const image=value('coverUrl','cover_url','cover','posterUrl','poster','image')||ld.image||ld.thumbnailUrl;
    const pic=Array.isArray(image)?image[0]:image;
    for(const link of [cover?.getAttribute?.('data-original'),cover?.getAttribute?.('data-large'),pic?.url||pic,cover?.getAttribute?.('data-src'),cover?.getAttribute?.('src'),meta('og:image'),meta('twitter:image')]){
      if(typeof link!=='string'||!link.trim()||link.length>1100)continue;
      try{
        const url=new URL(link,ltx?'https://ltxlib.dpdns.org/movie/'+code:'https://javdb.com/');
        if(url.protocol!=='https:'||url.username||url.password||url.port||!/\.(jpe?g|png|webp)$/i.test(url.pathname))continue;
        if(!/^(?:c[0-9]{1,2}\.jdbstatic\.com|(?:img|cdn)\.javdb\.com|javdb\.com|pics\.dmm\.co\.jp|ltxlib\.dpdns\.org)$/.test(url.hostname))continue;
        result.cover=url.origin+url.pathname;break;
      }catch{}
    }
    for(const k of Object.keys(result))if(!result[k]||!result[k].length&&Array.isArray(result[k]))delete result[k];
    if(Object.keys(result).length>1)return result;
  }catch{ /* Optional metadata must never prevent sending the selected link. */ }
}
function attachInfo(hit,meta){
  if(meta)hit.metadata={...meta,...hit.metadata};
  return hit;
}
function withPageInfo(p,ltxMeta,code){
  try{
    const javdb=!onLtx?pageInfo(document,code,'javdb'):undefined;
    const cached=GM_getValue(cacheKey(code));
    const sources=[cached?.expires>Date.now()?cached.hit:null,discovery?.expires>Date.now()?discovery.hit:null,
      verified?.expires>Date.now()?verified.hit:null,{metadata:ltxMeta},
      onLtx&&pageCode()===code?{metadata:pageInfo(document,code,'ltx')}:null];
    let ltx;
    for(const hit of sources)if(hit?.metadata?.code===code||hit?.metadata?.code===ltxCode(code))
      ltx={...ltx,...hit.metadata,code:bridgeCode(code)};
    if(ltx?.subtitle){p.subtitle=ltx.subtitle;delete ltx.subtitle}
    if(!ltx&&!javdb)return;
    const info={ltx,javdb};
    const encoder=new TextEncoder();
    for(const part of [null,javdb,ltx]){
      if(part)delete part.plot;
      if(encoder.encode(JSON.stringify(info)).length<=20000){p.page=info;break}
    }
  }catch{}
}
function movieRecords(data,code,root={},linkedData){
  if(!data||typeof data!=='object'||(data.mode&&data.mode!=='movie')||
     (data.code&&data.code!==code))return {};
  const items=data.firstPage?.items??data.items;
  if(!Array.isArray(items))return {};
  const exact=data.mode==='movie'&&data.code===code;
  const counts=data.firstPage?.statusCounts;
  if(exact&&!items.length&&data.firstPage?.total===0&&counts?.all===0)
    return {missing:true,error:'LTXLib：没有对应资源'};
  const match=codeMatch(code),magnets=new Map(),files=new Map();
  let pending=false,found=false,listed=false,metadata;
  for(const item of items){
    if(item?.code!==code)continue;
    metadata=metadata||pageInfo(root,code,'ltx',item,linkedData);
    found=true;
    // Gated movie pages can confirm a release without including its address.
    // Counts alone can describe another movie, or an entry still awaiting release.
    if(exact&&!item.pending&&!item.waiting&&!item.missing&&counts?.ok!==0&&
       ((Number.isSafeInteger(item.size)&&item.size>0)||(items.length===1&&counts?.ok===1)))listed=true;
    const resources=Array.isArray(item.resources)&&item.resources.length?item.resources:[item];
    for(const entry of resources){
      const raw=entry?.link;
      if(entry?.pending||item.linkPending||!raw)pending=true;
      if(typeof raw!=='string'||raw.length>16384)continue;
      const name=entry.name||item.linkName;
      if(typeof name==='string'&&!match.test(name)&&/(?:^|[^a-z0-9])(?:[a-z]{2,18}[-_ ]?\d{2,9}|\d{6}[-_]\d{3})(?![a-z0-9])/i.test(name))continue;
      const label=typeof name==='string'&&match.test(name)?name:code;
      const magnet=namedMagnet(raw,match,label);
      if(magnet)magnets.set(magnet.toLowerCase(),{magnet,label:label.slice(0,135)+' · '+magnet.slice(-8)});
      else addFile(files,ed2k(raw,match));
    }
  }
  if(magnets.size||files.size)return {rows:[...(magnets.size?magnets:files).values()],metadata};
  return {listed,pending,metadata,query:found&&pending&&data.gated===false&&exact};
}
function directResult(r,code,url,probe=false){
  const raw=r.responseText||'';
  const gate=/^cf-mitigated:\s*challenge\s*$/im.test(r.responseHeaders||'')||
    /<title\b[^>]*>\s*(?:just a moment|请验证您是真人)|<form\b[^>]*\bid=["']challenge-form["']|window\._cf_chl_opt\s*=/i.test(raw);
  if((r.status===200&&gate)||(r.status===403&&(gate||/challenge|just a moment|请验证您是真人/i.test(raw))))
    return {error:'LTXLib 返回浏览器验证页（HTTP '+r.status+'），未取得影片数据'+(probe?' ['+raw.length+' chars; '+(/cf-mitigated:\s*challenge/i.test(r.responseHeaders||'')?'header':/window\._cf_chl_opt/.test(raw)?'challenge config':'markup')+']':'')};
  if(r.finalUrl&&r.finalUrl.split(/[?#]/)[0]!==url)return {error:'LTXLib 返回了其他页面'};
  if(r.status===404)return {missing:true,error:'LTXLib：没有对应资源'};
  if(r.status===401||r.status===403)return {error:'LTXLib 访问受限（'+r.status+'）'};
  if(r.status!==200)return {error:'LTXLib 暂时不可用（'+r.status+'）'};
  // An inert template: never attach remote markup to JavDB or run the site's scripts.
  const t=document.createElement('template');
  t.innerHTML=r.responseText;
  const root=t.content;
  const scripts=[...root.querySelectorAll('script,style,noscript')];
  const linkedData=scripts.filter(n=>n.tagName==='SCRIPT'&&n.type==='application/ld+json');
  for(const node of scripts)node.remove();
  if(root.querySelector?.('input[type=password]'))return {error:'LTXLib 返回登录页（HTTP 200）'};
  const text=root.textContent.normalize('NFKC').replace(/\s/g,'').toUpperCase();
  if(/BACKEND.MAX_CONNREACHED|503SERVICEUNAVAILABLE/.test(text))return {error:'LTXLib 暂时不可用（503）'};
  if(/ACCESSDENIED|JUSTAMOMENT|请验证您是真人/.test(text))return {error:'LTXLib 访问受限'};
  if(text.includes('未找到与「'+code+'」匹配的作品'))return {missing:true,error:'LTXLib：没有对应资源'};
  const match=codeMatch(code);
  let records={};
  const init=scripts.find(n=>n.tagName==='SCRIPT'&&n.id==='__LTX_INIT__');
  const payload=init?.textContent||(/^\s*\{/.test(raw)?raw:'');
  if(payload&&payload.length<=4000000){
    try{records=movieRecords(JSON.parse(payload),code,root,linkedData)}catch{}
    if(records.rows||records.missing)return records;
  }
  const magnets=links(root);
  const metadata=records.metadata||pageInfo(root,code,'ltx',null,linkedData);
  const rows=magnets.filter(x=>namedMagnet(x.magnet,match,x.label));
  if(!probe&&rows.length)return {rows,metadata};
  // Report how far validation got without logging filenames or URLs.
  let checked=false,matched=false;
  const fileMatch={test(name){
    checked=true;
    const ok=match.test(name);
    if(ok)matched=true;
    return ok;
  }};
  const files=edFiles(root,fileMatch);
  if(!files.size){
    embeddedFiles(root.textContent,fileMatch,files);
    for(const node of scripts)if(node.tagName==='SCRIPT'&&node!==init)embeddedFiles(node.textContent,fileMatch,files);
    for(const node of root.querySelectorAll('[data-url],[data-link],[data-copy],[data-clipboard-text],textarea')){
      for(const value of [node.dataset?.url,node.dataset?.link,node.dataset?.copy,node.dataset?.clipboardText,node.value])
        embeddedFiles(value,fileMatch,files);
    }
  }
  if(files.size)return {rows:[...files.values()],metadata};
  if(rows.length)return {rows,metadata};
  // Some detail pages have a dedicated copy control but no linkPending
  // field. A bare protocol mention in text or a recommendation is insufficient.
  const detailCopy=!!root.querySelector?.('.resource-acts button.copy-btn')&&
    [...root.querySelectorAll('title,h1')].some(n=>match.test(n.textContent))&&
    [...root.querySelectorAll('.resource-acts button.copy-btn')].some(b=>/磁力|magnet|ed2k|电驴|電驢/i.test(copyCaption(b)));
  const reason=records.pending?'详情数据只有资源状态，链接需要网页加载':
    matched?'ED2K 番号匹配，但文件扩展名或尾标未通过核对':
    checked?'ED2K 文件名与当前番号不符，未通过核对':
    /ed2k(?::|%3a|\\u003a)/i.test(raw)?'ED2K 地址不完整或编码、文件名未通过核对':
    magnets.length||/magnet:\?/i.test(raw)?'磁力未通过核对，未取得有效 ED2K':
    root.querySelector?.('.resource-acts,.copy-btn')?'有复制控件，但响应中没有可读取的链接':
    /ed2k/i.test(raw)?'响应提到 ED2K，但未检测到地址，可能需要动态加载':
    '响应未包含可核对的链接，可能需要动态加载';
  return {error:'LTXLib HTTP 200：'+reason+' · 未提交任务',query:records.query,metadata,
    listed:(records.listed&&records.pending)||detailCopy,pending:records.pending===true||detailCopy};
}
function directRequest(url,options,parse){
  return new Promise(resolve=>{
    const fail=()=>resolve({error:'LTXLib 直连失败'});
    GM_xmlhttpRequest({url,anonymous:false,redirect:'error',timeout:5000,...options,
      onload:r=>{try{resolve(parse(r))}catch{fail()}},
      onerror:fail,onabort:fail,ontimeout:()=>resolve({error:'LTXLib 直连超时'})});
  });
}
function moviePage(code,probe=false){
  const url='https://ltxlib.dpdns.org/movie/'+code;
  return directRequest(url,{method:'GET'},r=>directResult(r,code,url,probe));
}
let discovery;
async function directLookup(code,probe=false){
  code=ltxCode(code);
  // A recent status GET can also supply the first step of a user-initiated lookup.
  const recent=!probe&&discovery?.code===code&&discovery.state==='available'&&discovery.expires>Date.now();
  const hit=recent?discovery.hit:await moviePage(code,probe);
  if(!hit.query)return hit;
  // Only ask for the current movie on an explicitly ungated detail page.
  const apiUrl='https://ltxlib.dpdns.org/api/items/query';
  const details=await directRequest(apiUrl,{method:'POST',headers:{'Content-Type':'application/json'},
    data:JSON.stringify({wantCodes:[code],status:'all',metadata:true,limit:1})},r=>{
    if(r.status!==200||(r.finalUrl&&r.finalUrl!==apiUrl))return {};
    const data=JSON.parse(r.responseText);
    if(data?.gated)return {};
    return movieRecords(data,code);
  });
  return details.rows?attachInfo({...details,source:'LTXLib 影片接口'},hit.metadata):attachInfo({...hit},details.metadata);
}
// A separate read-only path: no cache, web fallback, NAS API, clipboard or navigation.
GM_registerMenuCommand('只读测试 LTXLib 直连',async()=>{
  const value=prompt('输入番号（只核对链接，不下载）','SONE-892')?.trim().toUpperCase();
  if(!value)return;
  if(!/^[A-Z0-9]{2,18}(-[A-Z0-9]{1,12}){1,3}$/.test(value))return alert('番号格式不正确');
  alert(await probeOnly(value));
});
GM_registerMenuCommand('只读双例核对',async()=>{
  const results=[];
  for(const code of ['HMN-707','SONE-892'])results.push(await probeOnly(code));
  alert(results.join('\n\n'));
});
async function probeOnly(value){
  const hit=await directLookup(value,true).catch(()=>({error:'直连失败'}));
  if(!hit.rows?.length)return value+' · '+hit.error;
  const ed=hit.rows.filter(x=>x.uri);
  return value+' · HTTP 200 · '+(ed.length?'已核对 ED2K：'+ed.length+'\n'+ed.map(x=>x.label).join('\n'):
    '只找到匹配磁力，未取得 ED2K')+'\n未启动迅雷或提交下载';
}
// A request is scoped to a single code, one fresh id and a short lifetime.
// Never navigate or close a tab the user already had open.
async function pageLookup(code,open){
  code=ltxCode(code);
  if(!open&&typeof GM_addValueChangeListener!=='function')return null;
  const id=crypto.randomUUID(),key='lookup:'+id;
  const expires=Date.now()+(open?18000:12000);
  GM_setValue(key,{code,expires});
  let tab;
  try{
    if(open)tab=GM_openInTab('https://ltxlib.dpdns.org/movie/'+code+'#bridge='+id,{active:false,insert:true});
    else GM_setValue('ltx:request',id);
    for(let i=0;i<200&&Date.now()<expires;i++){
      await sleep(i<10?45:100);
      const val=GM_getValue(key);
      if(val?.code!==code)return null;
      if(tab?.closed&&!val.result)return {error:'LTXLib 临时页已关闭，未取得链接'};
      if(val.result)return {...val.result,source:open?'LTXLib 临时详情页':'LTXLib 已打开的详情页'};
      if(!open&&!val.accepted&&i>=5)return null;
    }
    return {error:GM_getValue(key)?.accepted?'LTXLib 已加载，等待同番号链接超时 · 未提交任务':
      'LTXLib 临时页没有响应，请检查网站验证和油猴运行权限 · 未提交任务'};
  }finally{
    GM_deleteValue(key);
    if(!open&&GM_getValue('ltx:request')===id)GM_deleteValue('ltx:request');
    tab?.close();
  }
}
async function resolveLtx(code){
  const page=await pageLookup(code,false);
  if(page?.rows?.length||page?.missing)return page;
  const hit=await directLookup(code);
  if(!page&&hit.pending&&!hit.rows?.length){
    if(pageCode()!==code||availability()!=='available')return {error:'当前页面已变化，未提交任务'};
    ltx.textContent='LTXLib 正在后台加载详情页，等待复制链接…';
    try{
      return attachInfo(await pageLookup(code,true)||{error:'LTXLib 临时页没有返回链接 · 未提交任务'},hit.metadata);
    }catch{return {error:'无法打开 LTXLib 临时页 · 未提交任务'}}
  }
  if(page?.error&&!hit.rows?.length)return {error:page.error+' · '+hit.error};
  return {...hit,source:hit.source||'LTXLib 直连'};
}
// Reuse an explicit read-only verification for the next click on this page.
// Never put a diagnostic response in persistent userscript storage.
let verified;
async function lookup(code,web){
  if(!web&&verified?.expires>Date.now())return verified.hit;
  if(onLtx){
    if(readingMovie)return {error:'LTXLib 正在读取链接，请稍后再试'};
    const key='lookup:'+crypto.randomUUID(),req={code,expires:Date.now()+18000};
    readingMovie=true;
    try{
      GM_setValue(key,req);
      const hit=await readMovie(key,req);
      return attachInfo({...hit,source:'LTXLib 当前页'},pageInfo(document,code,'ltx'));
    }finally{readingMovie=false;GM_deleteValue(key)}
  }
  const cache=cacheKey(code);
  const prev=GM_getValue(cache);
  if(!web&&prev?.expires>Date.now()&&prev.hit?.source?.startsWith('LTXLib'))return prev.hit;
  const hit=web?await pageLookup(code,true):await resolveLtx(code);
  if(hit?.rows?.length)GM_setValue(cache,{hit,expires:Date.now()+60000});
  return hit||{error:'LTXLib 未返回结果'};
}
const path=location.pathname;
function ltxHeading(){
  const pattern=codeMatch(path.slice(7));
  return [...document.querySelectorAll('main h1,main h2,.movie-title,.detail-title,h1')].find(n=>pattern.test(n.textContent))||
    (pattern.test(document.title)&&document.querySelector('.resource-acts'));
}
let field=onLtx?ltxHeading():document.querySelector('.video-meta-panel .first-block .value');
if(onLtx)for(let i=0;i<35&&!field&&location.pathname===path;i++){await sleep(150);field=ltxHeading()}
if(!field||document.getElementById('nasBridgeStatus'))return;
function pageCode(){
  if(field.isConnected===false||location.pathname!==path)return '';
  if(onLtx)return codeMatch(path.slice(7)).test((field.textContent||'')+' '+document.title)?path.slice(7):'';
  const value=field.innerText.normalize('NFKC').trim().toUpperCase().replace(/\s*[-_]\s*/g,'-');
  // Normalize only the complete JavDB identifier, never a title or filename.
  // Keep the serial as text so leading zeroes survive all status and add calls.
  const compact=/^([A-Z]{2,12})\s*(\d{2,6})$/.exec(value);
  if(compact&&!/^(UHD|HEVC|AVC|HDD|HDR|ISO|IMG|VID|MOV|MP|DVD)$/.test(compact[1]))
    return compact[1]+'-'+compact[2];
  return value;
}
function rowSize(row){
  const meta=row?.querySelector?.('.meta')?.textContent||row?.innerText||'';
  const m=meta.match(/(?:^|\s)(\d+(?:\.\d+)?)\s*([KMGT])i?B\b/i);
  if(!m)return;
  const bytes=Math.ceil(Number(m[1])*1024**('KMGT'.indexOf(m[2].toUpperCase())+1));
  return Number.isSafeInteger(bytes)&&bytes>0?bytes:undefined;
}
const code=pageCode();
if(!/^[A-Z0-9]{2,18}(-[A-Z0-9]{1,12}){1,3}$/.test(code))return;
const make=(tag,text='')=>{const e=document.createElement(tag);e.textContent=text;return e};
const bar=make('div'),library=make('span'),ltx=make('span'),actions=make('span'),refresh=make('button','重新检查');
bar.id='nasBridgeStatus';
bar.title='Emby NAS Bridge '+(typeof GM_info==='object'?GM_info.script?.version||'':'');
// Scope every selector to Bridge controls. JavDB and LTXLib may switch themes
// independently of the system, so let the host supply text and surface colors.
const styles=make('style',`
#nasBridgeStatus,.nas-bridge-send{
 --bridge-blue:#0065cc;--bridge-neutral:rgba(128,132,149,.13);
 font:normal 14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
 box-sizing:border-box;max-width:100%;min-width:0
}
#nasBridgeStatus{
 display:flex;align-items:center;gap:6px 10px;flex-wrap:wrap;
 padding:12px 14px;margin:10px 0;border:1px solid rgba(130,135,150,.23);border-radius:15px;
 background:rgba(128,132,149,.065);color:inherit;overflow-wrap:anywhere;white-space:normal;text-align:left
}
#nasBridgeStatus .bridge-library{font-weight:600}
#nasBridgeStatus .bridge-source{flex:1 1 135px}
#nasBridgeStatus .bridge-actions{display:flex;flex-wrap:wrap;align-items:center;gap:7px;flex:1 0 100%;min-width:0}
#nasBridgeStatus .bridge-actions:empty{display:none}
#nasBridgeStatus button.button,.nas-bridge-send.button.button{
 display:inline-flex;align-items:center;justify-content:center;box-sizing:border-box;
 font:inherit;font-weight:550;line-height:1.4;border:0;box-shadow:none;text-decoration:none;
 color:inherit;background:var(--bridge-neutral);border-radius:11px;cursor:pointer;
 min-height:44px;min-width:44px;max-width:100%;height:auto;white-space:normal;overflow-wrap:anywhere;
 padding:8px 13px;margin:0;flex-shrink:1
}
#nasBridgeStatus button.button.is-primary:not(:disabled){color:#fff;background:var(--bridge-blue)}
#nasBridgeStatus>button.button{background:none;padding:7px 5px;font-size:13px;text-decoration:underline;text-underline-offset:4px}
.nas-bridge-send.button.button{margin:4px 6px;background:rgba(64,144,252,.16);font-size:14px;max-width:calc(100% - 12px)}
#nasBridgeStatus button.button[hidden]{display:none}
#nasBridgeStatus button.button:disabled,.nas-bridge-send.button.button:disabled{opacity:.82;cursor:default}
#nasBridgeStatus button.button:focus-visible,.nas-bridge-send.button.button:focus-visible{outline:3px solid #3592ff;outline-offset:2px}
#nasBridgeStatus button.button:enabled:hover,.nas-bridge-send.button.button:enabled:hover{box-shadow:inset 0 0 0 2px #479dff}
#nasBridgeStatus button.button:enabled:active,.nas-bridge-send.button.button:enabled:active{filter:brightness(.87)}
@media(max-width:600px){
 #nasBridgeStatus{padding:10px;column-gap:8px}
 #nasBridgeStatus .bridge-actions>button:only-child{width:100%}
 .nas-bridge-send.button.button{font-size:13px;padding:8px}
}`);
document.head?.append(styles);
bar.setAttribute('role','group');
bar.setAttribute('aria-label','NAS Bridge');
library.className='bridge-library';ltx.className='bridge-source';actions.className='bridge-actions';
for(const status of [library,ltx])status.setAttribute('role','status');
refresh.type='button';refresh.className='button is-small is-light';
const verify=make('button','只读核对 LTXLib');
verify.type='button';verify.className='button is-small is-light';
verify.title='仅核对链接，不提交任务。链接待加载时会临时打开后台标签页并自动关闭。';
bar.append(library,ltx,actions,refresh,verify);
(field.closest?.('.panel-block')||field).after(bar);
const panel=field.closest?.('.video-meta-panel')||document.querySelector('.video-meta-panel');
function availability(){
  if(onLtx)return 'available';
  // The request button can remain after publication (PRED-785).
  // Some movies have an LTX ranking badge but no LTX category. Both markers
  // belong to this video's metadata, never navigation, comments or link names.
  const markers='.panel-block .value a[href*="/tags?"],.panel-block .ranking-tags a[href*="/rankings/top?"]';
  for(const a of panel?.querySelectorAll(markers)||[]){
    let url;
    try{url=new URL(a.getAttribute('href'),location.origin)}catch{continue}
    if(url.origin!==location.origin)continue;
    if(url.pathname==='/rankings/top'&&url.searchParams.get('t')==='ltx')return 'available';
    if(url.pathname==='/tags'&&(url.searchParams.get('c7')==='390'||/^LTX破解(?:版)?$/i.test(a.textContent.replace(/\s/g,''))))return 'available';
  }
  return discovery?.state||'checking';
}
function checkUnmarked(){
  // One GET per page check. No tab, clipboard, follow-up API or download here.
  if(discovery)return discovery.ready;
  const entry={code:ltxCode(code),state:'checking'};
  discovery=entry;
  entry.ready=moviePage(entry.code).catch(()=>({error:'LTXLib 直连失败'})).then(hit=>{
    entry.hit=hit;
    entry.state=hit.rows?.length||hit.listed?'available':hit.missing?'unavailable':'unknown';
    entry.expires=Date.now()+(entry.state==='unknown'?15000:60000);
  });
  return entry.ready;
}
function availabilityLabel(state){
  if(state==='available')return '有版本';
  if(state==='unavailable')return '无破解版';
  if(state==='checking')return '查询中…';
  const issue=discovery?.hit?.error;
  const reason=issue&&!issue.startsWith('LTXLib HTTP 200：')?issue.replace(/^LTXLib /,''):'未能确认版本';
  return reason+' · 请重新检查';
}
let busy=false,observer,watch,target;
const buttons=new Set();
let matchesCode=codeMatch(code);
const listSelector=['.magnet-links','#magnets-content'].flatMap(root=>
  ['magnet:','ed2k:','ed2k%3a'].map(s=>root+' a[href^="'+s+'" i]')).join(',');
const ltxName=s=>matchesCode.test(s)&&/(?:^|[^A-Z0-9])LTX(?![A-Z0-9])/i.test(s);
// Filename hints cannot prove identity. Ask only on a clear competing ID.
function rowConflict(label,names,match){
  for(const value of [label,...names]){
    const name=value.trim().split(/\r?\n/)[0];
    if(match.test(name))continue;
    const id=name.match(/^(?:[\w.-]+@)?(FC2[-_ ]*(?:PPV[-_ ]*)?\d{5,9}|[a-z]{2,24}[-_]\d{2,9})(?=$|[._ -])/i)?.[1];
    if(id&&!/^(?:1pondo|caribbean|h264|hevc|video|movie|part|disc|sample|cd)[-_]/i.test(id))return id;
  }
  return '';
}
function listResource(row,available){
  // Chromium may not serialize an ED2K address as a valid anchor URL.
  const raw=row.getAttribute?.('href')||row.href;
  if(!raw||row.isConnected===false||(row.matches&&!row.matches(listSelector)))return;
  // The magnet tab may be collapsed when the status request completes.
  // Use the actual filename, never neighboring badges, to identify the edition.
  const label=(row.querySelector?.('.name')?.textContent||row.innerText||row.textContent||'').trim();
  const uri=/^ed2k/i.test(raw)?ed2k(raw,matchesCode):undefined;
  if(!uri&&!magnetId(raw))return;
  const names=uri?[decodeURIComponent(uri.split('|')[2])]:new URL(raw).searchParams.getAll('dn');
  // A page-wide LTX category says nothing about other resources on that page.
  // Label the row only when its displayed name and link agree.
  const marked=available&&ltxName(label)&&names.length>0&&names.every(ltxName);
  const conflict=uri||marked?'':rowConflict(label,names,matchesCode);
  return {row,raw,label,conflict,src:marked?'LTX':'JavDB',uri,magnet:uri?undefined:raw};
}
function sameResource(a,b){
  return !!b&&a.row===b.row&&a.raw===b.raw&&a.src===b.src&&a.label===b.label;
}
function listResources(){
  const available=availability()==='available',rows=new Map();
  const anchors=document.querySelectorAll(listSelector);
  if(!onLtx){
    pageAlias=undefined;
    pageAlias=inferAlias(code,anchors);
    matchesCode=codeMatch(code);
  }
  for(const a of anchors){
    const item=listResource(a,available);
    if(item)rows.set(a,item);
  }
  return rows;
}
let webFallback;
function showThunder(rows,source,metadata){
  const files=rows.map(row=>ed2k(row.uri,matchesCode));
  if(!files.length||files.some(uri=>!uri))throw Error('ED2K 文件名与番号不匹配');
  for(const b of [...actions.children]){b.remove();buttons.delete(b)}
  ltx.textContent=source+' · 多条 LTX ED2K，请选择文件';
  files.forEach((uri,i)=>{
    const [,,name,size]=uri.split('|');
    const remote=action('LTX',{...rows[i],uri,source,metadata},
      '发送文件 '+(i+1)+' · '+(Number(size)/2**30).toFixed(2)+' GiB');
    remote.title=decodeURIComponent(name);
    remote.setAttribute('aria-label',remote.textContent+' · '+remote.title);
    actions.append(remote);
  });
}
function phaseText(phase){
  return ({queued:'等待中转调度',waiting:'等待下载',deferred:'等待刮削',local:'正在处理',
    notify:'正在通知 Emby',indexing:'等待 Emby 核对',cleanup:'复核入库并清理下载副本',
    skipped:'已有版本，已跳过',done:'处理完成',cancelled:'任务已取消'})[phase]||phase;
}
function resourceTotal(bytes,kind){
  if(!(bytes>0))return '总大小待确认';
  const unit=bytes>=2**30?'GiB':bytes>=2**20?'MiB':bytes>=1024?'KiB':'B';
  const scale={GiB:2**30,MiB:2**20,KiB:1024,B:1}[unit];
  return '总大小 '+(kind==='exact'?'':'约 ')+Number((bytes/scale).toFixed(3))+' '+unit;
}
function taskLabel(t){
  return (t.sizeBytes?resourceTotal(t.sizeBytes,t.sizeKind)+' · ':'')+taskState(t);
}
function taskState(t){
  if(t.error&&t.native&&!t.native.stale&&!['done','skipped','cancelled'].includes(t.phase)){
    const label={error:'失败',running:'下载中',pause:'已暂停',done:'已完成',missing:'未找到',wait:'等待',ready:'就绪'}[t.native.status]||'待核实';
    return '迅雷'+label+' · 中转记录 '+t.error;
  }
  if(['done','cancelled','skipped'].includes(t.phase))return phaseText(t.phase);
  if(t.error||t.detail?.startsWith('错误'))
    return '任务失败 · '+(t.error||t.detail)+' · 请在中转面板重试';
  if(t.thunder&&!t.online&&['queued','waiting'].includes(t.phase)&&!t.detail?.startsWith('NAS '))
    return '中转已接收 · 虚拟机迅雷离线';
  if(t.phase==='waiting'){
    if(t.detail==='迅雷下载中'&&t.pct===0&&t.received>0)
      return t.detail+' <1%';
    return (t.detail||'等待迅雷接单')+(t.pct!=null?' '+t.pct+'%':'');
  }
  return phaseText(t.phase);
}
async function trackSubmission(button,h,server,prefix='',restored=false,onTask){
  const current=()=>button.isConnected&&pageCode()===code;
  let failures=0;
  // A reopened tab already knows the current progress. Back off on long downloads.
  for(let i=restored?6:0;current();i++){
    await new Promise(resolve=>setTimeout(resolve,i<3?400:i<6?2000:i<15?5000:20000));
    if(!current()||globalThis.document?.hidden)return;
    let rows;
    try{
      rows=await api('/tasks',{h},server);
      failures=0;
    }catch(e){
      if(!current())return;
      if(++failures>=3){button.textContent='中转已接收 · '+e.message+' · 请查看面板';return}
      button.textContent='中转已接收 · 正在恢复进度查询';
      continue;
    }
    if(!current())return;
    const t=rows.find(row=>row.h===h);
    onTask?.(t);
    if(!t){button.textContent='未查到任务，请核对中转面板';return}
    const label=prefix+taskLabel(t);
    if(button.textContent!==label)button.textContent=label;
    if(['done','cancelled','skipped'].includes(t.phase))return t.phase;
    if(t.error||t.detail?.startsWith('错误'))return;
  }
}
const taskCode=s=>bridgeCode(s||'').replace(/_/g,'-').replace(/^FC2-PPV-(\d{5,9})$/,'FC2-$1');
async function activeTask(server){
  // Earlier bridges ignore the code filter and return their latest 100 rows.
  const rows=await api('/tasks',{code:bridgeCode(code)},server);
  if(!Array.isArray(rows))throw Error('NAS 任务列表无效');
  const t=rows.find(t=>taskCode(t.code)===taskCode(code)&&t.h&&t.phase&&
    !['done','cancelled','skipped'].includes(t.phase));
  if(!t||'thunder' in t||t.error)return t;
  // On those releases only a hash lookup includes live progress.
  const detail=(await api('/tasks',{h:t.h},server)).find(row=>row.h===t.h);
  if(!detail)throw Error('任务已变化');
  if(!['done','cancelled','skipped'].includes(detail.phase))return {...t,...detail};
}
let switching=null;
function canSwitch(t){
  return t?.h&&t.canSwitch!==false&&typeof t.replaceTid==='string'&&['queued','waiting'].includes(t.phase)&&Number(t.pct||0)<100;
}
function switchSnapshot(t,server){
  return {h:t.h,tid:t.replaceTid,src:t.src,server,size:t.sizeBytes,kind:t.sizeKind};
}
function showTask(t,server,button,restored=false){
  switching=null;
  // Keep a single disabled indicator in the stable header even when JavDB
  // replaces the original magnet row, or loads the LTX marker late.
  watch?.disconnect();
  if(!button?.isConnected)button=make('button');
  clearActions(button);
  button.type='button';button.className='button is-small is-primary';
  button.disabled=true;
  button.setAttribute('aria-live','off');
  const prefix=t.src==='LTX'?'LTX · ':t.src==='JavDB'?'普通版 · ':'';
  button.textContent=prefix+(restored?taskLabel(t):'中转已接收 · '+phaseText(t.phase));
  buttons.add(button);
  if(![...actions.children].includes(button))actions.append(button);
  // A queued job gets its Thunder ID later. Keep the control in place and use
  // the newest total and ID rather than closing over the first /add response.
  let change,latest;
  function updateChange(next){
    latest=next;
    if(!canSwitch(next)){
      if(change){change.remove();buttons.delete(change);change=null}
      return;
    }
    if(change)return;
    change=make('button','换链接');
    change.type='button';change.className='button is-small';
    change.onclick=e=>{
      if(!e.isTrusted||busy||target!==server||pageCode()!==code)return;
      if(!canSwitch(latest))return;
      switching=switchSnapshot(latest,server);
      inspect();
    };
    buttons.add(change);actions.append(change);
  }
  updateChange(t);
  if(!t.h||t.error||['done','skipped','cancelled'].includes(t.phase))return;
  trackSubmission(button,t.h,server,prefix,restored,updateChange).then(phase=>{
    if(phase&&button.isConnected&&pageCode()===code&&!busy&&!refresh.disabled&&!switching)return inspect();
  }).catch(()=>{
    if(button.isConnected&&pageCode()===code)button.textContent='中转已接收 · 查询失败，请查看面板';
  });
}
async function send(event,button,src,item){
  if(!event.isTrusted||busy||button.disabled||!button.isConnected||pageCode()!==code)return;
  function current(){
    if(!button.isConnected||pageCode()!==code||
       (item?.row&&!sameResource(item,listResource(item.row,availability()==='available')))||
       (src==='LTX'&&availability()!=='available')){
      button.textContent='资源已变化，请重新检查';button.disabled=true;return false;
    }
    return true;
  }
  if(!current())return;
  if(item?.conflict&&!confirm('当前影片是 '+code+'，这条磁力的文件名提示为 '+item.conflict+'。可能下载错片，仍要发送吗？'))return;
  if(item?.conflict&&!current())return;
  busy=true;
  const old=button.textContent,server=target;
  let lookupMs=0,attempted=false;
  button.disabled=true;button.textContent='发送中…';
  try{
    if(src==='LTX'&&!item?.uri&&!item?.row){
      // Only a user click may request additional links or submit a resource.
      button.textContent='获取链接中…';
      const web=item?.web===true;
      const lookupStart=Date.now();
      // Only an explicit row click can submit a JavDB resource. A row that
      // appears during lookup cannot replace or short-circuit the LTXLib result.
      ltx.textContent='正在从 LTX 获取链接…';
      const hit=await lookup(code,web).catch(()=>({error:web?'无法打开 LTXLib，请重试':'LTXLib 直连失败'}));
      if(!current())return;
      lookupMs=Date.now()-lookupStart;
      if(!hit.rows?.length){
        ltx.textContent='LTX：有版本 · '+(hit.error||'LTX 未返回链接').replace(/ · 未提交任务$/,'')+' · 未提交任务';
        if(!onLtx&&!web&&!hit.missing&&!webFallback?.isConnected){
          webFallback=action('LTX',{web:true},'改用网页获取');
          webFallback.title='在后台重新加载 LTXLib 详情页并尝试取链';
          actions.append(webFallback);
        }
        return;
      }
      if(hit.rows[0].uri&&hit.rows.length>1){showThunder(hit.rows,hit.source||'LTXLib',hit.metadata);return}
      button.textContent='发送中…';
      ltx.textContent='LTX：有版本 · '+(hit.source||'LTXLib')+(hit.rows[0].uri?' ED2K':' 磁力')+'（'+hit.rows.length+'）';
      const index=hit.rows.length===1?0:Number(prompt('选择资源序号\n'+hit.rows.map((x,i)=>(i+1)+' '+x.label).join('\n')))-1;
      if(!hit.rows[index])return;
      item={...hit.rows[index],source:hit.source,metadata:hit.metadata};
    }
    if(!current())return;
    const p=item.uri?{code,src,ed2k:ed2k(item.uri,matchesCode)}:
      {code,src,magnet:namedMagnet(item.magnet,src==='LTX'?matchesCode:null,item.label)};
    if(!p.ed2k&&!p.magnet)throw Error('链接未通过核对，请重新检查');
    if(p.ed2k)p.sizeBytes=Number(p.ed2k.split('|')[3]);
    else if(item.row)p.sizeBytes=rowSize(item.row);
    p.code=bridgeCode(code);
    if(pageAlias)p.catalogCode=pageAlias.full;
    p.origin=location.origin+location.pathname;
    const swap=switching;
    if(swap){
      if(swap.server!==server||src!==swap.src)throw Error('请选择和原任务相同的版本');
      const same=await sameDownload(swap,item);
      if(!current()||target!==server||switching!==swap)return;
      if(same){ltx.textContent='已是当前下载资源，请选择其他链接';return}
      if(!confirm('确认替换 '+code+' 的下载链接？\n原资源 '+resourceTotal(swap.size,swap.kind)+' · '+swap.h.slice(0,10)+'\n新资源 '+resourceTotal(p.sizeBytes,p.ed2k?'exact':'page')+(swap.tid?'\n确认后删除旧迅雷任务和已下载的文件，新链接从头下载。':'\n直接替换排队链接，保留原排队位置。'))||!current())return;
      p.replace=swap.h;p.replaceTid=swap.tid;p.discardOld=!!swap.tid;
    }
    withPageInfo(p,item.metadata,code);
    let submitted=Date.now();
    attempted=true;
    let r;
    for(let tries=0;;tries++){
      try{
        r=await api('/add',p,server);
        if(r.pausing)throw Error('NAS 版本过旧，请先更新中转服务');
        break;
      }catch(err){
        if(!swap||!err.switchBusy)throw err;
        button.textContent='NAS 正忙，等待换链…';
      }
      if(tries>=3||Date.now()-submitted>8000)throw Error('换链等待超时，请核对原任务');
      await new Promise(resolve=>setTimeout(resolve,1000));
      if(!current()||server!==target||switching!==swap)return;
    }
    // Once accepted, a list repaint must not turn success into a retry prompt.
    // Still validate the original row before every additional submission.
    if(r.conflict){
      if(!current())return;
      const upgrade=r.upgrade&&src==='LTX';
      const mode=prompt(code+' 已存在\n'+r.hits.map(x=>x.name).join('\n')+'\n输入 1 独立保留新版'+(upgrade?'，2 升级，收录后删除旧版':'')+'，取消则跳过');
      if((mode!=='1'&&!(upgrade&&mode==='2'))||!current())return;
      submitted=Date.now();
      r=await api('/add',{...p,mode:mode==='1'?'version':'upgrade'},server);
    }
    if(!bar.isConnected||pageCode()!==code||server!==target)return;
    if(r.error){
      button.title=r.error;
      showTask({...r,src:r.src||src},server,button,true);
      return;
    }
    if(r.phase==='cancelled')throw Error('任务已取消');
    if(!r.phase)throw Error('中转未确认任务，请检查中转面板');
    if(item.uri&&src==='LTX')
      ltx.textContent=(item.row?'JavDB 本页':item.source||'LTXLib')+' · LTX ED2K · '+decodeURIComponent(item.uri.split('|')[2]);
    button.title=(lookupMs?'LTXLib 取链 '+lookupMs+' ms · ':'')+'NAS 应答耗时 '+(Date.now()-submitted)+' ms';
    showTask({...r,src:r.src||src},server,button);
    if(r.subtitle)button.title+=' · 已附带 LTX 字幕链接';
    if(r.h){
      try{GM_setValue('nas:last-submit',{code:taskCode(code),at:Date.now()})}catch{}
    }
  }catch(e){
    // A timeout can occur after the bridge commits the task. Never replay /add.
    const now=connection();
    if(attempted&&bar.isConnected&&pageCode()===code&&server===target&&
       server.url===now.url&&server.token===now.token){
      try{
        const accepted=await activeTask(server);
        if(accepted&&bar.isConnected&&pageCode()===code&&server===target){
          if(switching&&accepted.h===switching.h){
            alert(e.message+'。换链未完成，原链接仍在任务列表中。');
          }
          showTask(accepted,server,button,true);return;
        }
      }catch{
        await inspect();return;
      }
    }
    if(!current())return;
    button.title=e.message;button.textContent='发送未确认 · 点击重试';button.disabled=false;alert(e.message);
  }
  finally{
    if(button.textContent==='发送中…'||button.textContent==='获取链接中…'){button.textContent=old;button.disabled=false}
    busy=false;
  }
}
function action(src,item,label){
  const b=make('button',label);
  b.type='button';b.className='button is-small is-primary';
  if(item?.row)b.className='button is-small nas-bridge-send';
  b.onclick=e=>{e.preventDefault();e.stopPropagation();return send(e,b,src,item)};
  buttons.add(b);
  const swap=switching;
  if(swap&&(item?.magnet||item?.uri)){
    const mark=same=>{
      if(switching!==swap||!buttons.has(b))return;
      b.disabled=same;
      if(same)b.textContent='当前链接 · '+resourceTotal(swap.size,swap.kind);
    };
    const same=sameDownload(swap,item);
    if(typeof same==='boolean')mark(same);
    else{b.disabled=true;same.then(mark)}
  }
  return b;
}
const added=new Map();
function manual(){
  observer?.disconnect();
  function sync(){
    const rows=listResources();
    for(const [row,{btn,item}] of added){
      if(!sameResource(item,rows.get(row))||!btn.isConnected){
        btn.remove();buttons.delete(btn);added.delete(row);
      }
    }
    for(const [a,item] of rows){
      if(added.has(a)||switching&&item.src!==switching.src)continue;
      const prefix=item.conflict?'⚠ 番号不符 · 发送到':item.src==='LTX'?'发送 LTX 到':'发送到';
      const candidate=switching?resourceTotal(item.uri?Number(item.uri.split('|')[3]):rowSize(item.row),item.uri?'exact':'page'):'';
      const btn=action(item.src,item,switching?'换成此链接 · '+candidate:prefix+(item.uri?'虚拟机迅雷':' NAS'));
      btn.title=item.conflict?'文件名提示 '+item.conflict+'，与当前番号 '+code+' 不符，请核对':(item.src==='LTX'?'LTX 版':'普通版')+' · 仅发送本行'+(item.uri?' ED2K':'磁力');
      const host=a.closest('.magnet-name')||a;
      host.after(btn);
      added.set(a,{btn,item});
    }
  }
  sync();
  observer=new MutationObserver(records=>{
    // Ignore progress text and unrelated page updates. Also handle replacing the
    // entire magnet list, not only appending rows inside its existing container.
    if(!records||records.some(record=>{
      const el=record.target.nodeType===1?record.target:record.target.parentElement;
      if(el?.closest('.magnet-links,#magnets-content'))return true;
      return [...record.addedNodes,...record.removedNodes].some(node=>node.nodeType===1&&
        (node.matches('.magnet-links,#magnets-content')||node.querySelector('.magnet-links,#magnets-content')));
    }))sync();
  });
  observer.observe(document.body||document.querySelector('.video-detail'),{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:['href','class','hidden']});
}
function clearActions(keep=null){
  observer?.disconnect();
  for(const b of buttons)if(b!==keep){b.remove();buttons.delete(b)}
  added.clear();
}
async function inspect(force=false){
  refresh.disabled=true;
  target=connection();
  const server=target;
  const current=()=>bar.isConnected&&pageCode()===code&&target===server;
  if(force){verified=undefined;GM_deleteValue(cacheKey(code))}
  if(discovery&&discovery.state!=='checking'&&(force||discovery.expires<=Date.now()))discovery=undefined;
  watch?.disconnect();clearActions();
  library.textContent='Emby：查询中…';
  let info,previous,blocked=false;
  function render(){
    if(!current())return;
    const state=availability();
    if(state===previous)return;
    previous=state;
    if(state==='checking')checkUnmarked().then(render);
    ltx.textContent='LTX：'+availabilityLabel(state);
    if(blocked)return;
    verify.hidden=state!=='available';
    clearActions();
    if(info===undefined||state==='checking')return;
    if(switching){
      const cancel=make('button','取消换链接');cancel.type='button';cancel.className='button is-small';
      cancel.onclick=()=>{if(!busy){switching=null;inspect()}};
      buttons.add(cancel);actions.append(cancel);
      ltx.textContent+=' · 原资源 '+resourceTotal(switching.size,switching.kind)+' · '+switching.h.slice(0,10)+' · 请选择另一条'+(switching.src==='LTX'?' LTX ':'普通版')+'链接';
    }
    if(!switching&&info?.ltx){ltx.textContent+=' · 已有 LTX，跳过重复下载';return}
    if(state==='available'&&(!switching||switching.src==='LTX')){
      const b=action('LTX',null,switching?'换为 LTX 提供的链接':'自动发送 LTX 到虚拟机迅雷');
      b.title='只发送 LTX 提供的同番号链接到虚拟机迅雷。要发送 JavDB 上的资源，请点击对应行的发送按钮。';
      actions.append(b);
    }
    if(!onLtx)manual();
  }
  render();
  if(panel){
    watch=new MutationObserver(render);
    watch.observe(panel,{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:['href','class']});
  }
  const status=api('/status',{code:bridgeCode(code),refresh:force},server).then(r=>{
    if(current())library.textContent='Emby：'+(r.count?r.versions.join(' + '):r.ltx?'LTX 已写入，待索引':'未入库');
    return r;
  }).catch(e=>{if(current())library.textContent='Emby：'+e.message;return null});
  try{
    const t=await activeTask(server);
    if(!current())return;
    if(switching&&canSwitch(t)&&t.h===switching.h&&t.src===switching.src&&server.url===switching.server.url&&server.token===switching.server.token){
      // Recheck immediately before listing candidates. Consent is requested
      // later for this snapshot, and the server must still match its exact ID.
      switching=switchSnapshot(t,server);
    }else switching=null;
    if(t&&!switching){
      blocked=true;
      showTask(t,server,null,true);
      return;
    }
    info=await status;
  }catch(e){
    if(!current())return;
    blocked=true;
    watch?.disconnect();
    const warning=make('span','无法确认下载状态 · '+e.message+' · 请重新检查');
    buttons.add(warning);actions.append(warning);
    return;
  }finally{
    if(target===server)refresh.disabled=false;
  }
  previous=undefined;
  render();
}
verify.onclick=async e=>{
  e.preventDefault();e.stopPropagation();
  if(!e.isTrusted||busy||refresh.disabled||pageCode()!==code||availability()!=='available')return;
  busy=true;verify.disabled=true;
  verified=undefined;
  ltx.textContent='LTXLib 核对中…';
  try{
    const hit=onLtx?await lookup(code,true):await resolveLtx(code);
    if(pageCode()!==code||availability()!=='available')return;
    if(hit.rows?.length)verified={hit,expires:Date.now()+60000};
    ltx.textContent=hit.rows?.length?code+' · '+hit.source+' · 已核对'+
      (hit.rows[0].uri?' ED2K':'磁力')+' '+hit.rows.length+' 条 · 未提交任务':hit.error;
  }catch{ltx.textContent='LTXLib 核对失败 · 未提交任务'}
  finally{busy=false;verify.disabled=false}
};
refresh.onclick=e=>{if(e.isTrusted&&!busy&&!refresh.disabled)return inspect(true)};
function resumePage(){
  if(!document.hidden&&!busy&&!refresh.disabled&&bar.isConnected&&pageCode()===code)return inspect();
}
document.addEventListener?.('visibilitychange',resumePage);
globalThis.addEventListener?.('pageshow',e=>{if(e.persisted)resumePage()});
if(typeof GM_addValueChangeListener==='function')
  GM_addValueChangeListener('nas:last-submit',(_key,_old,data,remote)=>{
    if(remote&&data?.code===taskCode(code))resumePage();
  });
await inspect();
})();
