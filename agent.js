'use strict';
const endpoint='http://192.168.8.10:8765/thunder';
const key='__AGENT_KEY__';
const text=new TextEncoder();
let lastLog='',lastLogAt=0;
const recentErrors=[];
function paintLog(){
  const target=document.querySelector('pre');
  if(!target)return;
  target.textContent=(lastLog?new Date(lastLogAt).toLocaleTimeString()+'  '+lastLog:'')+
    (recentErrors.length?'\n\n本次连接的异常上报（最近 50 条，并非当前失败总数）：\n'+recentErrors.join('\n'):'');
}
function log(s){
  const now=Date.now();
  if(s===lastLog&&now>=lastLogAt&&now-lastLogAt<15000)return;
  lastLog=s;lastLogAt=now;paintLog();
}
function reportLog(p,status){
  // Only identifiers already visible to this paired client. Never log resource URLs, names, secrets or exception text.
  const reasons={ed2k:'ED2K 下载失败',torrent:'磁力下载失败',missing:'任务不存在',detail:'读取详情失败',transfer:'回传失败',
    multipart:'分卷未确认',files:'文件清单异常',storage:'下载盘不可用',pending:'创建未确认',path:'路径不一致'};
  const reason=Object.prototype.hasOwnProperty.call(reasons,p.reason)?reasons[p.reason]:'任务异常';
  const tid=/^[0-9]{1,24}$/.test(String(p.tid||''))?String(p.tid):'未分配';
  const ref=/^[a-f0-9]{40,64}$/i.test(String(p.h||''))?p.h.slice(0,12):'未知';
  recentErrors.unshift(new Date().toLocaleTimeString()+'  '+status+' · '+reason+' · 迅雷 ID '+tid+' · Bridge '+ref);
  if(recentErrors.length>50)recentErrors.pop();paintLog();
}
const delay=ms=>new Promise(r=>setTimeout(r,ms));
async function api(p,data){
  const controller=new AbortController();
  const timer=setTimeout(()=>controller.abort(),30000);
  try{
    const head=text.encode(JSON.stringify({...p,key})+'\n');
    const body=new Uint8Array(head.length+(data?.byteLength||0));
    body.set(head);
    if(data)body.set(data instanceof Uint8Array?data:new Uint8Array(data),head.length);
    const r=await fetch(endpoint,{method:'POST',body,signal:controller.signal,redirect:'error'});
    if(!r.ok)throw Error('NAS HTTP '+r.status);
    const answer=await r.json();
    if(p.op==='error')reportLog(p,answer.turn===false?'NAS 未接纳此次上报':'NAS 已接收');
    return answer;
  }catch(e){
    if(p.op==='error')reportLog(p,'NAS 回执未确认');
    throw e;
  }finally{clearTimeout(timer)}
}
async function digest(bytes){
  return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),b=>b.toString(16).padStart(2,'0')).join('');
}
async function pull(id,file,offset,size){
  const a=await xunlei.tasks.file.access({taskId:id,fileIndex:file.i});
  const controller=new AbortController();
  const timer=setTimeout(()=>controller.abort(),60000);
  try{
    const range=offset+'-'+(offset+size-1);
    const r=await fetch(a.url,{signal:controller.signal,redirect:'error',headers:{Range:'bytes='+range}});
    if(r.status!==206||Number(r.headers.get('Content-Length'))!==size||
       r.headers.get('Content-Range')!=='bytes '+range+'/'+file.size){
      await r.body?.cancel();throw Error('Invalid file range');
    }
    const bytes=await r.arrayBuffer();
    if(bytes.byteLength!==size)throw Error('Short file range');
    return bytes;
  }finally{clearTimeout(timer)}
}
function safePart(s){
  return typeof s==='string'&&!!s&&!/[\\/:*?"<>|\x00-\x1f]|[. ]$/.test(s);
}
function safeFile(f){
  return safePart(f?.name)&&(f.path==null||f.path===''||
    (typeof f.path==='string'&&f.path.replace(/[\\/]$/,'').split(/[\\/]/).every(safePart)));
}
function validName(s){
  return safePart(s)&&!s.startsWith('.')&&text.encode(s).length<=240;
}
function inTaskFolder(actual,root,bt){
  if(typeof actual!=='string')return false;
  const dir=actual.replace(/[\\/]+$/,'').replace(/\//g,'\\').toLowerCase();
  root=root.toLowerCase();
  if(dir===root)return true;
  // Multi-file torrents may report the BT folder under our dedicated hash.
  const child=dir.slice(root.length+1);
  return bt&&dir.startsWith(root+'\\')&&safePart(child);
}
const video=/\.(mp4|mkv|avi|mov|wmv|ts|m4v|webm|iso|m2ts|mts|vob|flv|rmvb|mpg|mpeg|3gp|asf|m2v|divx|ogv|mxf)$/i;
const subtitle=/\.(srt|ass|ssa|vtt|sub|idx)$/i;
const validSize=n=>Number.isSafeInteger(n)&&n>0&&n<120*2**30;
function ed2kFile(uri){
  const match=typeof uri==='string'&&/^ed2k:\/\/\|file\|([^|]+)\|([1-9]\d*)\|[a-f0-9]{32}\|\/$/i.exec(uri);
  if(!match)return null;
  try{
    const name=decodeURIComponent(match[1]),size=Number(match[2]);
    return validName(name)&&video.test(name)&&validSize(size)?{name,size}:null;
  }catch{return null}
}
// A short second chapter must never be discarded as an advertising clip.
function ed2kNames(expected,h){
  const names=[expected.name,'index.html'];
  if(/[^\x00-\x7f]/.test(expected.name))names.push(h+expected.name.slice(expected.name.lastIndexOf('.')));
  return names;
}
function matchesEd2kName(expected,h,name){
  return ed2kNames(expected,h).some(base=>{
    if(base===name)return true;
    const i=base.lastIndexOf('.');
    return base!=='index.html'&&name.startsWith(base.slice(0,i))&&name.endsWith(base.slice(i))&&
      /^\([1-9]\d{0,2}\)$/.test(name.slice(i,name.length-base.length+i));
  });
}
const tenMusume=/^(?:4k688\.com@)?\d{6}[-_]\d{2}-10MU$/i;
function ambiguousVideo(f){
  // Even unsupported formats must prevent whole-task deletion.

  if(!video.test(f.name))return false;
  const stem=f.name.normalize('NFKC').replace(video,'');
  if(tenMusume.test(stem))return false;
  return /\d{2,}(?:[AB上下]|(?:part|cd|disc|disk|vol)\d+)(?:[._ -]|$)|\d{2,}[._ -]+(?:0|00|[1-9]\d)(?:[._ -]|$)/i.test(stem);
}
function splitVideo(files){
  if(files.some(ambiguousVideo))return true;
  const names=files.filter(f=>video.test(f.name)).map(f=>f.name.normalize('NFKC').toUpperCase().replace(video,''));
  if(names.length===1&&/^KIRARI VOL (\d{1,2}) [–-] [^()]+ \(MKD-(\d{2})\)$/.test(names[0])&&
     Number(names[0].match(/VOL (\d+)/)[1])===Number(names[0].slice(-3,-1)))return false;
  const roots=new Set(names);
  return names.some(name=>{
    if(tenMusume.test(name))return false;
    // A Japanese series volume inside a descriptive title is not a disc suffix.
    name=name.replace(/([\u3040-\u9fff])\s+VOL\.\d{2,3}\s+(?=[\u3040-\u9fff])/g,'$1 ');
    if(/(?:^|[\W_])(?:CD|PART|DISC|DISK|VOL)[\W_]*\d+|第\s*\d+\s*[部分卷]|\d{2,9}[._ -]+(?:\(|\[)?0?[1-9](?:[\W_]|$)/.test(name))return true;
    const m=name.match(/^(.+?)[ ._-]+(?:\d{1,2}|[AB]|上|下)(?:[ ._-]+(?:LTX|C))?$/);
    if(!m||!/\d{2,}/.test(m[1]))return false;
    if(roots.has(m[1]))return true;
    roots.add(m[1]);
    return false;
  });
}
function numberedParts(list){
  // Require one uninterrupted series. Ignore small unrelated ad clips only.
  const parts=[];
  let key;
  for(const f of list){
    if(subtitle.test(f.name)&&f.download!==false)return null;
    if(!video.test(f.name)){if(ambiguousVideo(f))return null;continue;}
    const m=f.name.match(/^([a-z0-9@_. -]*\d{2,9})([._ -])(0?[1-9]|1[0-2])([-_. ]C)?\.(mp4|wmv)$/i);
    if(!m){
      if(!discardableClip(f))return null;
      continue;
    }
    const id=JSON.stringify([m[1].replace(/^489155\.com@(?=FC2PPV-\d+$)/i,''),m[2],m[4],m[5].toLowerCase()]);
    if(key&&key!==id)return null;
    key=id;
    parts.push({f,n:Number(m[3])});
  }
  parts.sort((a,b)=>a.n-b.n);
  if(parts.length<2||parts.some(({n},i)=>n!==i+1))return null;
  return parts.map(({f})=>f);
}
// A renamed archive or unsupported container must not be lost when a task
// and its entire download directory are removed.
// A small, explicitly named photo gallery is not a video volume.
// All other archives, including .partNN.rar and .rNN, stay protected.
function galleryAttachment(f){
  return validSize(f.size)&&f.size<=16*1024**2&&
    /^(?:gallery|photos?|pictures?|pics?|写真|圖片|图片)(?:[-_ ]\d{1,12})?\.(?:rar|zip|7z)$/i.test(f.name);
}
function unhandledMedia(f){
  if(f.download===false||video.test(f.name)||subtitle.test(f.name)||galleryAttachment(f))return false;
  return /\.(?:ogm|ogv|f4v|rm|3g2|m2p|m4s|bdmv|mpls|m3u8|tsv|mod|tod|dvr-ms|wtv|h26[45]|hevc|rar|r\d\d|zip|z\d\d|7z|\d{3,4}|part\d+|xltd)$/i.test(f.name)||
    (f.size>=128*1024**2&&!/\.(?:apk|exe)$/i.test(f.name));
}
// Only propose these companions to a NAS that will verify their durations
// against the actual pinned files before accepting the main video.
function companionPair(main,others){
  if(!main||!validSize(main.size)||main.size<1024**3||others.length!==2||
     !/^[a-z]{2,12}-\d{2,9}\.mp4$/i.test(main.name))return false;
  const base=main.name.slice(0,-4).toLowerCase();
  return ['food','hd'].every(s=>others.some(f=>f.name.toLowerCase()===base+'-'+s+'.mp4'&&
    validSize(f.size)&&f.size<=96*1024**2&&f.size*32<main.size&&f.status==='done'&&f.download!==false));
}
function completeSeries(list,files){
  if(list.some(unhandledMedia))return false;
  if(!splitVideo(list)){
    const remaining=list.filter(f=>video.test(f.name)&&!files.some(r=>(r.original||r.name)===f.name&&r.size===f.size));
    if(files.length===1&&files[0].companions){
      const clips=files[0].companions;
      return Array.isArray(clips)&&clips.length===2&&companionPair(files[0],remaining)&&
        remaining.every(f=>clips.some(c=>c.name===f.name&&c.size===f.size));
    }
    return remaining.every(discardableClip);
  }
  const parts=numberedParts(list);
  return !!parts&&parts.length===files.length&&parts.every((f,i)=>f.name===files[i].name&&f.size===files[i].size);
}
function discardableClip(f){
  if(validSize(f.size)&&f.size<=40*1024**2&&
     /^(?:想追蹤最新,最熱,最火,最牛,最給力的影片通通在這,快加入吧!|免費註冊即可觀賞影片,還等什麼,快加入吧!|房间火爆uun56\.com|点击观看 uun59\.com)\.mp4$/i.test(f.name))return true;
  if(validSize(f.size)&&f.size<=64*1024**2&&/^(?:UUE?\d{2}\.mp4|594\.wmv)$/i.test(f.name))return true;
  if(validSize(f.size)&&f.size<=32*1024**2&&/\.(mp4|wmv)$/i.test(f.name)&&
     /(?:gm\.gm85\.cc|uuf39\.com|直播|赌场|荷官|裸聊|视频聊天|聊天网|遊戲|游戏|试玩|試玩)/i.test(f.name)&&
     !splitVideo([f])&&!/[a-z]{2,12}[-_ ]+\d{2,9}/i.test(f.name))return true;
  return !/\.(iso|m2ts|mts|vob|flv|rmvb|mpg|mpeg|3gp|asf|m2v|divx|ogv|mxf)$/i.test(f.name)&&validSize(f.size)&&f.size<=32*1024**2&&!splitVideo([f])&&
    !/(?:fc2[-_ ]*(?:ppv[-_ ]*)?\d{5,9}|[a-z]{2,12}[-_ ]*\d{2,9})(?![a-z0-9])/i.test(f.name);
}
function chooseFiles(list,expected,probeClips=false){
  const videos=list.filter(f=>video.test(f.name));
  if(expected||videos.length<2)return list;
  // Keep the original Thunder index. Never substitute a completed trailer
  // for an unfinished main file or guess between equal-sized candidates.
  if(videos.some(f=>!Number.isSafeInteger(f.size)||f.size<=0))return [];
  videos.sort((a,b)=>b.size-a.size);
  const extra=videos.slice(1);
  if(!extra.every(discardableClip)){
    if(!probeClips||list.length!==3||!companionPair(videos[0],extra))return [];
    videos[0]={...videos[0],companions:extra.map(({name,size})=>({name,size}))};
  }
  if(videos[0].size===videos[1].size||videos[0].download===false)return [];
  const subs=list.filter(f=>subtitle.test(f.name));
  const stem=videos[0].name.replace(video,'').toLowerCase();
  if(subs.some(f=>!f.name.toLowerCase().startsWith(stem+'.')))return [];
  return [videos[0],...subs];
}
// Count failures at the same Thunder operation only. NAS outages and
// interruptions after a successful range read are not local download errors.
const failures=new Map();
function failedAgain(nonce,step){
  const prior=failures.get(nonce);
  const count=prior?.step===step?prior.count+1:1;
  if(failures.size>=256&&!prior)failures.delete(failures.keys().next().value);
  failures.set(nonce,{step,count});
  return count>=3;
}
function errorIs(e,pattern){
  return pattern.test(e?.code)||pattern.test(String(e));
}
async function taskDetail(p){
  let d,missing=false;
  try{
    d=await xunlei.tasks.detail({id:p.tid});
    if(!d?.status)throw Error('No Thunder detail');
    if(d.id==null||String(d.id)===p.tid){
      if(failures.get(p.nonce)?.step==='detail')failures.delete(p.nonce);
      return d;
    }
    missing=true;
  }catch(e){
    missing=errorIs(e,/\b(?:task_)?not_found\b/i);
    if(!missing&&!failedAgain(p.nonce,'detail'))throw e;
  }
  if(p.action==='cleanup')await api({...p,op:'cleaned',deleted:false,reason:missing?'missing':'detail'});
  else await api({...p,op:'error',reason:missing?'missing':'detail'});
  failures.delete(p.nonce);
}
// Polling already supplies the heartbeat. Only suppress acknowledged, identical
// observations; changed byte counts matter for the NAS disk-space budget.
const progressAck=new Map();
function runningDownload(t){
  return ['running','downloading'].includes(t?.status)&&Number.isSafeInteger(t.progress?.downloaded)&&
    t.progress.downloaded>=0&&(!t.size||t.progress.downloaded<t.size);
}
function ownedTask(p,t,path){
  const list=t?.meta?.res?.files;
  return String(t.id)===p.tid&&localStorage.getItem('claim-'+p.nonce)===p.tid&&
    inTaskFolder(t.meta?.opts?.path,path,!p.ed2k)&&(!list||Array.isArray(list)&&list.every(safeFile));
}
// Thunder exposes file status before the parent torrent finishes. Only a
// small, explicit set of non-media attachments may still be outstanding.
// Keep the original file indexes for the transfer and re-run at cleanup.
function attachmentsOnly(t){
  const list=t.meta?.res?.files;
  if(!['running','downloading','wait','error'].includes(t.status)||!Array.isArray(list)||
     !list.length||!list.every(safeFile)||list.some(unhandledMedia))return false;
  const pending=list.filter(f=>f.status!=='done'&&f.download!==false);
  if(!pending.length||!pending.every(f=>validSize(f.size)&&
      (galleryAttachment(f)||f.size<=1024**2&&/\.(url|htm|html|mht|mhtml|txt|nfo|webloc)$/i.test(f.name)||
       f.size<=16*1024**2&&/\.(jpg|jpeg|png|webp|gif)$/i.test(f.name))))return false;
  const media=list.filter(f=>video.test(f.name)||subtitle.test(f.name));
  if(!media.some(f=>video.test(f.name))||media.some(f=>f.status!=='done'||f.download===false||
     !validSize(f.size)||!validName(f.name)))return false;
  const keep=splitVideo(media)?numberedParts(media):chooseFiles(media,null,true);
  return !!keep?.length&&keep.length<=32&&new Set(keep.map(f=>f.name.toLowerCase())).size===keep.length;
}
async function yieldReceipt(p){
  const {h,nonce,tid,permit}=p;
  if(!/^[0-9a-f]{32}$/.test(permit)||!/^\d{1,24}$/.test(tid))throw Error('Invalid receipt');
  const slot='claim-'+nonce,mark='yield-'+permit;
  let deleted=localStorage.getItem(mark)==='deleted:'+tid;
  if(!deleted&&localStorage.getItem(mark)==='pending:'+tid&&localStorage.getItem(slot)===tid){
    // A lost delete response may only be reconciled, never repeated.
    try{await xunlei.tasks.detail({id:tid})}
    catch(e){
      if(!errorIs(e,/\b(?:task_)?not_found\b/i))throw e;
      deleted=true;
      localStorage.setItem(mark,'deleted:'+tid);
    }
  }
  const saved=localStorage.getItem(mark);
  const protectedPrefix='protected:'+tid;
  const protectedProgress=saved===protectedPrefix||saved?.startsWith(protectedPrefix+':');
  const observed=protectedProgress&&saved.startsWith(protectedPrefix+':')?saved.slice(protectedPrefix.length+1):'';
  const n=/^\d+$/.test(observed)?Number(observed):null;
  const protectedReceived=Number.isSafeInteger(n)&&n>0&&n<2**50?n:undefined;
  const result=await api({op:'yieldReceipt',h,nonce,tid,permit,deleted,protectedProgress:!!protectedProgress,protectedReceived});
  if(!result?.accepted)return;
  if(deleted&&localStorage.getItem(slot)===tid)localStorage.removeItem(slot);
  localStorage.removeItem(mark);
  progressAck.delete(nonce);
}
async function yieldSlow(p){
  const {h,nonce,tid}=p,path='T:\\Downloads\\'+h;
  const ownedDownload=(p,t,path)=>ownedTask(p,t,path)&&runningDownload(t)&&validSize(t.size);
  const ready=t=>!p.ed2k&&p.probeClips===true&&attachmentsOnly(t);
  const check=await xunlei.tasks.detail({id:tid});
  // Never ask for destructive low-speed rotation when the first direct
  // detail read has bytes (independent of any older NAS policy).
  if(!ownedDownload(p,check,path)||ready(check))return;
  if(check.progress.downloaded!==0){
    const received=check.progress.downloaded,total=check.size;
    progressAck.delete(nonce);
    // Push the directly read positive observation without ever recursively
    // acting on a legacy server's checkSlow response.
    return api({op:'progress',protocol:'requeue-v2',h,nonce,tid,received,total,
      active:true,paused:false,pct:Math.min(100,Math.floor(100*received/total))});
  }
  const start=Date.now();
  const {permit,limit,maxReceived}=await api({op:'yieldPermit',protocol:'requeue-v2',h,nonce,tid,total:check.size,received:check.progress.downloaded});
  if(!/^[0-9a-f]{32}$/.test(permit))return;
  const latest=await xunlei.tasks.detail({id:tid});
  const elapsed=Date.now()-start;
  const delta=latest?.progress?.downloaded-check.progress.downloaded;
  const mark='yield-'+permit;
  const verified=ownedDownload(p,latest,path)&&latest.size===check.size&&Number.isSafeInteger(maxReceived)&&
    delta>=0&&Number.isSafeInteger(limit)&&limit>0;
  if(verified&&(ready(latest)||latest.progress.downloaded!==0||maxReceived!==0||elapsed<0||elapsed>=5000||delta>=limit*Math.max(0.1,elapsed/1000))){
    // No delete was attempted. Re-evaluate only after a fresh slow interval.
    const observed=latest.progress.downloaded;
    localStorage.setItem(mark,'protected:'+tid+(observed>0?':'+observed:''));
  }else if(verified){
    localStorage.setItem(mark,'pending:'+tid);
    const result=await xunlei.tasks.delete({id:tid,deleteFiles:true});
    localStorage.setItem(mark,(result?.deleted===true?'deleted:':'kept:')+tid);
  }
  return yieldReceipt({h,nonce,tid,permit});
}
async function reportProgress(p,bytes,pct){
  const old=progressAck.get(p.nonce),now=Date.now();
  if(p.scheduler&&old&&old.tid===p.tid&&old.pct===pct&&old.total===bytes.total&&
      old.received===bytes.received&&old.active===bytes.active&&old.paused===bytes.paused&&
      now>=old.at&&now-old.at<10000)return;
  const answer=await api({op:'progress',protocol:'requeue-v2',h:p.h,nonce:p.nonce,tid:p.tid,pct,...bytes});
  if(p.scheduler)progressAck.set(p.nonce,{at:now,tid:p.tid,pct,...bytes});
  if(answer?.checkSlow==='requeue-v2'&&bytes.active&&p.scheduler)return yieldSlow(p);
}
async function deleteClaim(p,slot,path){
  if(!/^[0-9]{1,24}$/.test(p.tid)||!/^[0-9a-f]{32}$/.test(p.token))return;
  const switching=p.historical===2;
  const request={h:p.h,nonce:p.nonce,tid:p.tid,token:p.token,switchDelete:switching};
  async function ack(result){
    const reply=await api({...request,op:'deleteReceipt',result});
    if(reply.accepted&&['missing','deleted'].includes(result)&&
       [p.tid,'removed:'+p.token].includes(localStorage.getItem(slot)))localStorage.removeItem(slot);
  }
  if(localStorage.getItem(slot)==='removed:'+p.token)return ack('deleted');
  if(localStorage.getItem(slot)!==p.tid)return ack('claim');
  const grant=await api({...request,op:'deleteCheck'});
  if(!grant.allowed)return ack('blocked');
  const whole=switching&&p.wholeTask===true&&grant.wholeTask===true;
  let d;
  try{d=await xunlei.tasks.detail({id:p.tid})}
  catch(e){if(errorIs(e,/\b(?:task_)?not_found\b/i))return ack('missing');throw e}
  if(!d||String(d.id)!==p.tid||localStorage.getItem(slot)!==p.tid||
     !inTaskFolder(d.meta?.opts?.path,path,!p.ed2k))return ack('identity');
  if(whole){
    if(!['running','downloading','wait','pause','paused','error','ready','done'].includes(d.status))return ack('active');
  }else if(switching){
    const n=d.progress?.downloaded;
    if(!['running','downloading','wait','pause','paused','error','ready'].includes(d.status)||
       !Number.isSafeInteger(n)||n<0||(d.size>0&&n>=d.size)||attachmentsOnly(d))return ack('active');
  }else if(d.progress?.downloaded!==0||!(p.historical?['error']:['error','wait','pause','paused']).includes(d.status))
    return ack('active');
  const list=d.meta?.res?.files;
  if(list!=null&&(!Array.isArray(list)||!list.every(safeFile)))return ack('files');
  if(switching&&!whole&&list?.some(f=>f.status==='done'&&video.test(f.name)&&f.download!==false))return ack('active');
  const result=await xunlei.tasks.delete({id:p.tid,deleteFiles:true});
  if(result?.deleted!==true)return ack('refused');
  localStorage.setItem(slot,'removed:'+p.token);
  return ack('deleted');
}
async function previousDownload(p,path){
  for(const nonce of p.previousClaims||[]){
    const id=localStorage.getItem('claim-'+nonce);
    if(id==='pending')return true;
    if(!id||!/^\d{1,24}$/.test(id))continue;
    let d;
    try{d=await xunlei.tasks.detail({id})}
    catch(e){if(errorIs(e,/\b(?:task_)?not_found\b/i))continue;throw e}
    if(!d||String(d.id)!==id||!d.meta?.opts?.path)throw Error('Cannot verify previous claim');
    if(inTaskFolder(d.meta.opts.path,path,!p.ed2k)&&
       !(d.status==='error'&&d.progress?.downloaded===0))return true;
  }
  return false;
}
async function job(p){
  if(!/^[0-9a-f]{40}$/.test(p.h)||!/^[0-9a-f]{32}$/.test(p.nonce))throw Error('Invalid job');
  const slot='claim-'+p.nonce;
  const path='T:\\Downloads\\'+p.h;
  if(p.action==='deleteV1')return deleteClaim(p,slot,path);
  if(p.action==='yieldReceipt')return yieldReceipt(p);
  if(p.action==='cleanup'){
    progressAck.delete(p.nonce);
    async function acknowledge(){
      await api({...p,op:'cleaned',deleted:true});
      localStorage.removeItem(slot);
    }
    if(localStorage.getItem(slot)==='deleted:'+p.tid)return acknowledge();
    const refuse=reason=>api({...p,op:'cleaned',deleted:false,reason});
    if(p.receiptOnly)return refuse('receipt');
    if(!localStorage.getItem(slot))return refuse('claim_missing');
    if(localStorage.getItem(slot)!==p.tid)return refuse('claim_changed');
    const t=await taskDetail(p);
    if(!t)return;
    const list=t.meta?.res?.files;
    if(localStorage.getItem(slot)!==p.tid)return refuse('claim_changed');
    if(t.status!=='done'&&!(p.files?.[0]?.mediaOnly===true&&attachmentsOnly(t)))return refuse('incomplete');
    if(String(t.id)!==p.tid)return refuse('identity');
    if(!inTaskFolder(t.meta?.opts?.path,path,true))return refuse('folder');
    if(!Array.isArray(list)||!list.length||!list.every(safeFile))return refuse('unsafe');
    if(!Array.isArray(p.files)||!p.files.length||!completeSeries(list,p.files))return refuse('series');
    if(list.some(f=>subtitle.test(f.name)&&f.download!==false&&!p.files.some(r=>(r.original||r.name)===f.name&&r.size===f.size)))
      return refuse('subtitle');
    if(!p.files.every(f=>list.filter(item=>item.status==='done'&&
        item.name===(f.original||f.name)&&item.size===f.size).length===1))return refuse('manifest');
    const result=await xunlei.tasks.delete({id:p.tid,deleteFiles:true});
    if(result?.deleted!==true)return refuse('refused');
    localStorage.setItem(slot,'deleted:'+p.tid);
    return acknowledge();
  }
  if(!p.tid){
    progressAck.delete(p.nonce);
    let id=localStorage.getItem(slot);
    if(!id){
      const expected=p.ed2k&&ed2kFile(p.ed2k);
      if(p.ed2k&&!expected)return api({...p,op:'error',reason:'files'});
      if(p.createOnce){
        if(await previousDownload(p,path))return api({...p,op:'error',reason:'duplicate'});
        if(localStorage.getItem(slot))return;
        const permit=await api({op:'createCheck',h:p.h,nonce:p.nonce});
        if(permit.residue)return api({...p,op:'error',reason:'duplicate'});
        if(!permit.allowed||localStorage.getItem(slot))return;
      }
      localStorage.setItem(slot,'pending');
      let t;
      try{
        const name=expected&&(ed2kNames(expected,p.h)[2]||expected.name);
        const url=expected&&name!==expected.name?p.ed2k.replace(/^(ed2k:\/\/\|file\|)[^|]+/i,(_,prefix)=>prefix+name):p.ed2k;
        t=await xunlei.tasks.create({req:{url:url||'magnet:?xt=urn:btih:'+p.h},opts:expected?{path,name}:{path}});
      }catch(e){
        if(errorIs(e,/\bstorage_failed\b/i)){
          if(localStorage.getItem(slot)==='pending')localStorage.removeItem(slot);
          return api({...p,op:'error',reason:'storage'});
        }
        // An ambiguous failure might already have created a task.
        return api({...p,op:'error',reason:'pending'});
      }
      id=String(t?.id);
      if(!/^[0-9]{1,24}$/.test(id))return api({...p,op:'error',reason:'pending'});
      localStorage.setItem(slot,id);
    }
    if(id==='pending'&&p.createOnce){
      await api({op:'createCheck',h:p.h,nonce:p.nonce});
      return;
    }
    if(!/^[0-9]{1,24}$/.test(id))return api({...p,op:'error',reason:'pending'});
    p.tid=String(id);
    await api({...p,op:'progress',pct:0});
  }
  const d=await taskDetail(p);
  if(!d)return;
  const bytes={};
  if(Number.isSafeInteger(d.size)&&d.size>0)bytes.total=d.size;
  const downloaded=d.progress?.downloaded;
  if(Number.isSafeInteger(downloaded)&&downloaded>=0)bytes.received=downloaded;
  const mediaOnly=!p.ed2k&&p.probeClips===true&&ownedTask(p,d,path)&&attachmentsOnly(d);
  if(mediaOnly||d.status==='done'||d.status==='error')progressAck.delete(p.nonce);
  if(!mediaOnly&&d.status==='error')return api({...p,...bytes,op:'error',reason:p.ed2k?'ed2k':'torrent'});
  if(!d.meta?.opts?.path&&d.status!=='done')return reportProgress(p,bytes,0);
  if(!inTaskFolder(d.meta?.opts?.path,path,!p.ed2k))return api({...p,op:'error',reason:'path'});
  if(!mediaOnly&&d.status!=='done'){
    const owned=ownedTask(p,d,path);
    bytes.active=owned&&runningDownload(d);
    bytes.paused=owned&&['pause','paused'].includes(d.status);
    const pct=bytes.total?Math.min(100,Math.floor(100*(bytes.received||0)/bytes.total)):0;
    log(d.status+' '+pct+'%');
    return reportProgress(p,bytes,pct);
  }
  const expected=p.ed2k&&ed2kFile(p.ed2k);
  const list=d.meta?.res?.files;
  if(!Array.isArray(list)||!list.every(safeFile)||
     (p.ed2k&&(!expected||list.length!==1||list[0].size!==expected.size||
        !matchesEd2kName(expected,p.h,list[0].name))))
    return api({...p,op:'error',reason:'files'});
  if(list.some(unhandledMedia))return api({...p,op:'error',reason:'multipart'});
  const candidates=list.map((f,i)=>({
    name:expected?expected.name:f.name.replace(/^\.(?=[a-z]{2,12}-\d{2,6}[_-]4k\.(?:mp4|ass|ssa|srt|vtt|idx|sub)$)/i,''),original:f.name,size:f.size,i,status:f.status,download:f.download
  })).filter(f=>video.test(f.name)||(subtitle.test(f.name)&&f.download!==false));
  const parts=!expected&&splitVideo(candidates)?numberedParts(candidates):null;
  if(!parts&&splitVideo(candidates))return api({...p,op:'error',reason:'multipart'});
  const files=parts||chooseFiles(candidates,expected,p.probeClips===true);
  if((!parts&&files.filter(f=>video.test(f.name)).length!==1)||files.length>32||
     files.some(f=>f.status!=='done'||f.download===false||!validSize(f.size)||!validName(f.name))||
     new Set(files.map(f=>f.name.toLowerCase())).size!==files.length){
    log('Unexpected files '+String(list.length));
    return api({...p,op:'error',reason:'files'});
  }
  if(p.scheduler&&!(await api({...p,op:'finish',mediaOnly})).turn)return;
  const plan=await api({...p,op:'plan',files,mediaOnly,native:true,mainOnly:files!==candidates&&files.length===1});
  if(plan?.wait)return;
  if(plan?.native){log('NAS native transfer '+plan.pct+'%');return}
  let q=await api({...p,op:'next',batch:true});
  // A v2 NAS can receive adjacent ranges while committing the previous
  // one. Never speculate across files or retry from a client-side position.
  const block=4194304;
  const started=Date.now();
  let sent=0;
  let span=block*8;
  function readWindow(f,start){
    const length=Math.min(span,f.size-start);
    return pull(p.tid,f,start,length).then(bytes=>({bytes}),error=>({error}));
  }
  while(!q.done){
    const {index,offset}=q;
    const f=files[index];
    if(!Number.isInteger(index)||!f||!Number.isSafeInteger(offset)||offset<0||offset>=f.size)throw Error('Invalid slice');
    let start=offset,pending=readWindow(f,start);
    const queue=[];
    async function confirm(){
      const {reply,pos,size}=queue.shift();
      const {answer,error}=await reply;
      if(error)throw error;
      if(pos+size<f.size&&(answer.done||answer.index!==index||answer.offset!==pos+size))
        throw Error('Unexpected NAS acknowledgement');
      if(pos+size===f.size&&!answer.done&&!(Number.isInteger(answer.index)&&answer.index>index))
        throw Error('Missing file acknowledgement');
      q=answer;
      sent+=size;
      const rate=(sent/1000/Math.max(1,Date.now()-started)).toFixed(1);
      log('NAS transfer '+Math.floor(100*(pos+size)/f.size)+'% | '+rate+' MB/s');
    }
    try{
      while(start<f.size){
        let result=await pending;
        if(result.error&&span>block&&f.size-start>block){
          span=block;
          result=await readWindow(f,start);
        }
        if(result.error){
          while(queue.length)await confirm();
          if(!failedAgain(p.nonce,'range:'+index+':'+start))throw result.error;
          await api({...p,op:'error',reason:'transfer'});
          failures.delete(p.nonce);
          return;
        }
        failures.delete(p.nonce);
        const end=start+result.bytes.byteLength;
        pending=end<f.size?readWindow(f,end):null;
        for(let pos=start;pos<end;){
          const batch=span>block&&q.batchSize!==undefined;
          const window=batch&&[2,3].includes(q.window)?q.window:1;
          const size=Math.min(batch?span:block,f.size-pos);
          while(queue.length>=window)await confirm();
          const previous=queue[queue.length-1];
          if(q.done||q.index!==index||(!previous&&(q.offset!==pos||(batch?q.batchSize:q.size)!==size))||
             (previous&&(q.offset!==queue[0].pos||pos!==previous.pos+previous.size||previous.size!==span)))
            throw Error('Unexpected NAS offset');
          const data=new Uint8Array(result.bytes,pos-start,size);
          const sum=await digest(data);
          const reply=api({...p,op:'chunk',batch,window,index,offset:pos,digest:sum},data)
            .then(answer=>({answer}),error=>({error}));
          queue.push({reply,pos,size});
          if(queue.length>=window)await confirm();
          pos+=size;
        }
        start=end;
      }
      while(queue.length)await confirm();
    }finally{
      // On disconnect let outstanding requests settle before asking the NAS
      // for its durable offset. A failed acknowledgement is not permission to replay.
      await Promise.all(queue.map(entry=>entry.reply));
    }
  }
}
// Only read IDs already in this mini-app's own persisted claim store.
// No global tasks.list permission, no update/create/delete in this audit.
const failureStates=new Map([['running','running'],['downloading','running'],['wait','wait'],['ready','ready'],
  ['pause','pause'],['paused','pause'],['done','done'],['error','error']]);
function failureResult(d){
  const status=failureStates.get(d?.status)||'unknown';
  const n=d?.progress?.downloaded;
  return {status,received:status!=='unknown'&&Number.isSafeInteger(n)&&n>=0&&n<2**50?n:null};
}
async function inspectFailure(claim){
  if(!/^[0-9a-f]{40}$/.test(claim.h)||!/^[0-9a-f]{32}$/.test(claim.nonce)||!/^\d{1,24}$/.test(claim.tid))return;
  const p={h:claim.h,nonce:claim.nonce,tid:claim.tid};
  let result={status:'unverified',received:null};
  if(localStorage.getItem('claim-'+p.nonce)===p.tid){
    try{
      const d=await xunlei.tasks.detail({id:p.tid});
      if(String(d?.id)===p.tid&&inTaskFolder(d.meta?.opts?.path,'T:\\Downloads\\'+p.h,!claim.ed2k))
        result=failureResult(d);
    }catch(e){result={status:errorIs(e,/\b(?:task_)?not_found\b/i)?'missing':'unknown',received:null}}
  }
  await api({op:'failureAuditReport',...p,...result});
}
let claimCursor=0;
async function inspectUnmatched(jobs){
  const n=localStorage.length;
  if(!Number.isInteger(n)||n<1||typeof localStorage.key!=='function')return;
  const active=new Set(jobs.map(j=>j.tid).filter(Boolean));
  let queried=0;
  for(let seen=0;seen<Math.min(24,n)&&queried<6;seen++){
    const key=localStorage.key((claimCursor++)%n);
    if(typeof key!=='string'||!/^claim-[0-9a-f]{32}$/.test(key))continue;
    const nonce=key.slice(6),tid=localStorage.getItem(key);
    if(!/^\d{1,24}$/.test(tid||'')||active.has(tid))continue;
    queried++;
    let d;
    try{d=await xunlei.tasks.detail({id:tid})}catch{continue}
    if(String(d?.id)!==tid||d.status!=='error'||!['ed2k','bt'].includes(d.protocol))continue;
    const dir=d.meta?.opts?.path;
    if(typeof dir!=='string')continue;
    const normalized=dir.replace(/[\\/]+$/,'').replace(/\//g,'\\').toLowerCase();
    const m=/^t:\\downloads\\([a-f0-9]{40})(?:\\([^\\]+))?$/.exec(normalized);
    if(!m||m[2]&&!safePart(m[2]))continue;
    const p={h:m[1],nonce,tid,ed2k:d.protocol==='ed2k'};
    if(!ownedTask(p,d,'T:\\Downloads\\'+p.h))continue;
    // The server will keep an unmatched observation separately, never promote
    // it to a trusted deletion receipt or change the original task.
    await api({op:'failureAuditDiscover',h:p.h,nonce,tid,...failureResult(d)});
  }
}
let failureAuditAt=0,failureAuditRunning=false;
function maybeAuditFailures(jobs){
  if(failureAuditRunning||Date.now()-failureAuditAt<60000)return;
  failureAuditAt=Date.now();failureAuditRunning=true;
  // Old service versions deny the optional audit API. Leave downloads alone.
  (async()=>{
    const p=await api({op:'failureAuditPlan'});
    if(!Array.isArray(p?.claims)||p.claims.length>6)return;
    for(const claim of p.claims)await inspectFailure(claim);
    await inspectUnmatched(jobs);
  })().catch(()=>{}).finally(()=>{failureAuditRunning=false});
}
const running=new Map();
let stablePolls=0,lastQueue='';
async function tick(){
  const p=await api({op:'poll',many:true,wait:true,slowQueue:true,pauseStatus:true,failureAudit:true,deleteV1:true,switchDelete:true,createV1:true});
  const jobs=p.jobs||(p.h?[p]:[]);
  if(p.failureAudit===true)maybeAuditFailures(jobs);
  if(progressAck.size){
    const active=new Set(jobs.map(j=>j.nonce));
    for(const nonce of progressAck.keys())if(!active.has(nonce))progressAck.delete(nonce);
  }
  for(const item of jobs){
    if(running.has(item.h))continue;
    const work=job({...item,scheduler:!!p.jobs})
      .catch(e=>log('Check task: '+String(e).slice(0,140)))
      .finally(()=>running.delete(item.h));
    running.set(item.h,work);
  }
  if(!running.size)log('Online | Waiting for NAS tasks');
  const identity=jobs.map(item=>item.h+':'+item.tid).join(',');
  const stable=identity===lastQueue&&jobs.length&&jobs.every(item=>item.tid&&!item.action);
  stablePolls=stable?Math.min(6,stablePolls+1):0;
  lastQueue=identity;
  if(!p.waited)return 2000;
  if(!jobs.length)return 0;
  return stablePolls<3?700:stablePolls<6?1200:2000;
}
async function run(){
  while(true){
    try{await delay(await tick())}catch(e){log('Check connection: '+String(e).slice(0,140));await delay(2000)}
  }
}
run();
