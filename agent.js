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
async function job(p){
  if(!/^[0-9a-f]{40}$/.test(p.h)||!/^[0-9a-f]{32}$/.test(p.nonce))throw Error('Invalid job');
  const slot='claim-'+p.nonce;
  const path='T:\\Downloads\\'+p.h;
  if(p.action==='cleanup'){
    if(localStorage.getItem(slot)==='deleted:'+p.tid)return api({...p,op:'cleaned',deleted:true});
    const t=await xunlei.tasks.detail({id:p.tid});
    const list=t.meta?.res?.files;
    const safe=localStorage.getItem(slot)===String(p.tid)&&t.status==='done'&&String(t.id)===p.tid&&
      t.meta.opts.path.replace(/[\\/]+$/,'').toLowerCase()===path.toLowerCase()&&
      list?.length===p.files.length&&list.every((f,i)=>f.status==='done'&&f.name===(p.files[i].original||p.files[i].name)&&
        f.size===p.files[i].size&&!/[\\/:]/.test(f.name)&&!/(^|[\\/])\.\.([\\/]|$)|^([\\/]|[a-z]:)/i.test(f.path||''));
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
      const t=await xunlei.tasks.create({req:{url:p.ed2k||'magnet:?xt=urn:btih:'+p.h},opts:p.ed2k?{path,name:decodeURIComponent(p.ed2k.split('|')[2])}:{path}});
      id=t.id;
      localStorage.setItem(slot,id);
    }
    if(id==='pending')return api({...p,op:'error'});
    p.tid=String(id);
    await api({...p,op:'progress',pct:0});
  }
  const d=await xunlei.tasks.detail({id:p.tid});
  if(!d.meta?.opts?.path && d.status!=='error' && d.status!=='done')return api({...p,op:'progress',pct:0});
  if(!d.meta?.opts?.path || d.meta.opts.path.replace(/[\\/]+$/,'').toLowerCase()!==path.toLowerCase()||d.status==='error'){
    return api({...p,op:'error'});
  }
  if(d.status!=='done'){
    const pct=d.size?Math.floor(100*d.progress.downloaded/d.size):0;
    log(d.status+' '+pct+'%');
    return api({...p,op:'progress',pct});
  }
  const expected=p.ed2k?decodeURIComponent(p.ed2k.split('|')[2]):null;
  const files=d.meta.res.files.map((f,i)=>{
    const alias=expected&&d.meta.res.files.length===1&&f.name==='index.html'&&
      Number(p.ed2k.split('|')[3])===f.size;
    return {name:alias?expected:f.name,original:f.name,size:f.size,i,status:f.status};
  })
      .filter(f=>/\.(mp4|mkv|avi|mov|wmv|ts|m4v|webm|srt|ass|ssa|vtt|sub|idx)$/i.test(f.name));
  if(files.filter(f=>/\.(mp4|mkv|avi|mov|wmv|ts|m4v|webm)$/i.test(f.name)).length!==1||
     files.length>32||files.some(f=>f.status!=='done'||!f.size||/[\\/]/.test(f.name))){
    log('Unexpected files '+JSON.stringify(d.meta.res.files).slice(0,230));
    return api({...p,op:'error'});
  }
  await api({...p,op:'plan',files});
  let q=await api({...p,op:'next',batch:true});
  // The NAS is the only authority for the next offset. Keep uploads serial;
  // overlap local reads with the preceding window, never two NAS writes.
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
        const size=Math.min(batch?span:block,f.size-pos);
        if(q.done||q.index!==index||q.offset!==pos||(batch?q.batchSize:q.size)!==size)
          throw Error('Unexpected NAS offset');
        const data=new Uint8Array(result.bytes,pos-start,size);
        log('NAS transfer '+Math.floor(100*pos/f.size)+'%');
        q=await api({...p,op:'chunk',batch,index,offset:pos,digest:await digest(data)},data);
        pos+=size;
        sent+=size;
        const rate=(sent/1000/Math.max(1,Date.now()-started)).toFixed(1);
        log('NAS transfer '+Math.floor(100*pos/f.size)+'% | '+rate+' MB/s | '+(batch?'32':'4')+' MiB mode');
      }
      start=end;
    }
  }
}
async function run(){
  while(true){
    try{
      const p=await api({op:'poll'});
      if(p.h)await job(p);
      else log('Online  |  Waiting for NAS tasks');
    }catch(e){log('Check connection or task: '+String(e).slice(0,140))}
    await delay(5000);
  }
}
run();
