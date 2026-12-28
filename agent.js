'use strict';
const endpoint='http://192.168.8.10:8765/thunder';
const key='__AGENT_KEY__';
const text=new TextEncoder();
const log=s=>document.querySelector('pre').textContent=new Date().toLocaleTimeString()+'  '+s;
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
    return await r.json();
  }finally{clearTimeout(timer)}
}
async function digest(bytes){
  return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),b=>b.toString(16).padStart(2,'0')).join('');
}
async function pull(id,i,offset,size){
  const a=await xunlei.tasks.file.access({taskId:id,fileIndex:i});
  const controller=new AbortController();
  const timer=setTimeout(()=>controller.abort(),60000);
  try{
  const r=await fetch(a.url,{signal:controller.signal,headers:{Range:'bytes='+offset+'-'+(offset+size-1)}});
  if(r.status!==206||Number(r.headers.get('Content-Length'))!==size||
     !r.headers.get('Content-Range')?.startsWith('bytes '+offset+'-'+(offset+size-1)+'/')){
    await r.body?.cancel();throw Error('Invalid file range');
  }
  const bytes=await r.arrayBuffer();
  if(bytes.byteLength!==size)throw Error('Short file range');
  return bytes;
  }finally{clearTimeout(timer)}
}
function inTaskFolder(actual,root,bt){
  if(typeof actual!=='string')return false;
  const dir=actual.replace(/[\\/]+$/,'').replace(/\//g,'\\').toLowerCase();
  root=root.toLowerCase();
  if(dir===root)return true;
  // Multi-file torrents may report the BT folder under our dedicated hash.
  const child=dir.slice(root.length+1);
  return bt&&dir.startsWith(root+'\\')&&!!child&&!/[\\/:*?"<>|\x00-\x1f]|[. ]$/.test(child);
}
function chooseFiles(list,expected){
  const video=/\.(mp4|mkv|avi|mov|wmv|ts|m4v|webm)$/i;
  const videos=list.filter(f=>video.test(f.name));
  if(expected||videos.length<2)return list;
  // Keep the original Thunder index. Never substitute a completed trailer
  // for an unfinished main file or guess between equal-sized candidates.
  if(videos.some(f=>!Number.isSafeInteger(f.size)||f.size<=0))return [];
  videos.sort((a,b)=>b.size-a.size);
  if(videos[0].size===videos[1].size||videos[0].download===false)return [];
  return [videos[0]];
}
async function job(p){
  if(!/^[0-9a-f]{40}$/.test(p.h)||!/^[0-9a-f]{32}$/.test(p.nonce))throw Error('Invalid job');
  const slot='claim-'+p.nonce;
  const path='T:\\Downloads\\'+p.h;
  if(p.action==='cleanup'){
    if(localStorage.getItem(slot)==='deleted:'+p.tid)return api({...p,op:'cleaned',deleted:true});
    const t=await xunlei.tasks.detail({id:p.tid});
    const list=t.meta?.res?.files;
    const safe=localStorage.getItem(slot)===String(p.tid)&&t.status==='done'&&String(t.id)===p.tid&&
      inTaskFolder(t.meta?.opts?.path,path,true)&&Array.isArray(list)&&list.length>0&&
      list.every(f=>f.name&&!/[\\/\x00-\x1f:]/.test(f.name)&&!/^\.{1,2}$/.test(f.name)&&
        !/(^|[\\/])\.\.([\\/]|$)|^[\\/]|:/.test(f.path||''))&&
      p.files.length>0&&p.files.every(f=>list.filter(item=>item.status==='done'&&
        item.name===(f.original||f.name)&&item.size===f.size).length===1);
    if(!safe)return api({...p,op:'cleaned',deleted:false});
    const result=await xunlei.tasks.delete({id:p.tid,deleteFiles:true});
    if(result.deleted!==true)throw Error('Thunder did not confirm cleanup');
    localStorage.setItem(slot,'deleted:'+p.tid);
    await api({...p,op:'cleaned',deleted:true});
    localStorage.removeItem(slot);
    return;
  }
  if(!p.tid){
    let id=localStorage.getItem(slot);
    if(!id){
      localStorage.setItem(slot,'pending');
      if(p.ed2k&&!/^ed2k:\/\/\|file\|[^|]+\|[1-9]\d*\|[a-f0-9]{32}\|\/$/.test(p.ed2k))throw Error('Bad ED2K');
      let t;
      try{
        t=await xunlei.tasks.create({req:{url:p.ed2k||'magnet:?xt=urn:btih:'+p.h},opts:p.ed2k?{path,name:decodeURIComponent(p.ed2k.split('|')[2])}:{path}});
      }catch(e){
        if(/\bstorage_failed\b/.test(String(e)))return api({...p,op:'error',reason:'storage'});
        throw e;
      }
      id=t.id;
      localStorage.setItem(slot,id);
    }
    if(id==='pending')return api({...p,op:'error',reason:'pending'});
    p.tid=String(id);
    await api({...p,op:'progress',pct:0});
  }
  const d=await xunlei.tasks.detail({id:p.tid});
  if(!d.meta?.opts?.path && d.status!=='error' && d.status!=='done')return api({...p,op:'progress',pct:0});
  if(!d.meta?.opts?.path || !inTaskFolder(d.meta.opts.path,path,!p.ed2k)||d.status==='error'){
    return api({...p,op:'error',reason:d.status==='error'?(p.ed2k?'ed2k':'torrent'):'path'});
  }
  if(d.status!=='done'){
    const pct=d.size?Math.floor(100*d.progress.downloaded/d.size):0;
    log(d.status+' '+pct+'%');
    return api({...p,op:'progress',pct,total:d.size,received:d.progress?.downloaded});
  }
  const expected=p.ed2k?decodeURIComponent(p.ed2k.split('|')[2]):null;
  const candidates=d.meta.res.files.map((f,i)=>{
    const alias=expected&&d.meta.res.files.length===1&&f.name==='index.html'&&
      Number(p.ed2k.split('|')[3])===f.size;
    return {name:alias?expected:f.name,original:f.name,size:f.size,i,status:f.status,download:f.download};
  })
      .filter(f=>/\.(mp4|mkv|avi|mov|wmv|ts|m4v|webm|srt|ass|ssa|vtt|sub|idx)$/i.test(f.name));
  const files=chooseFiles(candidates,expected);
  if(files.filter(f=>/\.(mp4|mkv|avi|mov|wmv|ts|m4v|webm)$/i.test(f.name)).length!==1||
     files.length>32||files.some(f=>f.status!=='done'||!f.size||/[\\/]/.test(f.name))){
    log('Unexpected files '+String(d.meta.res.files.length));
    return api({...p,op:'error',reason:'files'});
  }
  if(p.scheduler&&!(await api({...p,op:'finish'})).turn)return;
  const plan=await api({...p,op:'plan',files,native:true,mainOnly:files!==candidates});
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
    return pull(p.tid,f.i,start,length).then(bytes=>({bytes}),error=>({error}));
  }
  while(!q.done){
    const {index,offset}=q;
    const f=files[index];
    if(!f||!Number.isSafeInteger(offset)||offset<0||offset>=f.size)throw Error('Invalid slice');
    let start=offset,pending=readWindow(f,start);
    const queue=[];
    async function confirm(){
      const {reply,pos,size}=queue.shift();
      const {answer,error}=await reply;
      if(error)throw error;
      if(pos+size<f.size&&(answer.done||answer.index!==index||answer.offset!==pos+size))
        throw Error('Unexpected NAS acknowledgement');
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
        if(result.error)throw result.error;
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
const running=new Map();
async function tick(){
  const p=await api({op:'poll',many:true});
  const jobs=p.jobs||(p.h?[p]:[]);
  for(const item of jobs){
    if(running.has(item.h))continue;
    const work=job({...item,scheduler:!!p.jobs})
      .catch(e=>log('Check task: '+String(e).slice(0,140)))
      .finally(()=>running.delete(item.h));
    running.set(item.h,work);
  }
  if(!running.size)log('Online | Waiting for NAS tasks');
}
async function run(){
  while(true){
    try{await tick()}catch(e){log('Check connection: '+String(e).slice(0,140))}
    await delay(2000);
  }
}
run();
