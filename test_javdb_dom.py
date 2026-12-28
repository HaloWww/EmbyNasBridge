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
<div class="video-detail"><div class="video-meta-panel">
 <div class="panel-block first-block"><span class="value"><a>JQJ</a>-016</span></div>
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
if(test==='collapsed'||test==='visible')addLtx();
if(test==='visible')list.parentElement.hidden=false;
const posts=[];
let gets=0;
const GM_getValue=k=>k==='url'?location.origin:k==='token'?'x'.repeat(32):undefined;
const GM_registerMenuCommand=()=>{};
function GM_xmlhttpRequest(r){
  if(r.method==='GET'){
    gets++;
    return r.onload({status:200,finalUrl:r.url,responseText:'<h1>JQJ-016</h1>'});
  }
  if(r.url===location.origin+'/add')posts.push(JSON.parse(r.data));
  r.onload({status:200,responseText:r.url.endsWith('/status')?'{"count":0,"ltx":false}':'{"phase":"queued"}'});
}
function alert(s){document.body.dataset.error=s}
function prompt(){throw Error('Unexpected prompt')}
</script>
<script>const ready = """ + source[source.index('(async function(){'):] + """
</script>
<script>
(async()=>{
  await ready;
  const bar=document.getElementById('nasBridgeStatus');
  const actions=bar.children[2];
  const send=()=>actions.firstElementChild.onclick({isTrusted:true,preventDefault(){},stopPropagation(){}});
  if(test==='late')addLtx(); // Same tick, before MutationObserver delivery.
  if(test==='empty'){
    await send();
    if(posts.length||!bar.textContent.includes('HTTP 200'))throw Error('expected empty lookup');
    addLtx();
    await new Promise(resolve=>setTimeout(resolve,10));
  }
  if(actions.childElementCount!==1)throw Error('ambiguous primary buttons');
  await send();
  const job=posts[0];
  if(gets!==(test==='empty'?1:0)||posts.length!==1||job?.src!=='LTX'||job?.code!=='JQJ-016'||
     job.magnet!=='magnet:?xt=urn:btih:'+'3'.repeat(40)||job.sizeBytes!==Math.ceil(4.80*1024**3))
    throw Error('wrong resource: '+gets+' lookups, '+posts.length+' submissions; '+bar.innerText);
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
        self.wfile.write(page.encode())

cases=('/visible','/collapsed','/late','/empty')
with tempfile.TemporaryDirectory() as tmp,ThreadingHTTPServer(('127.0.0.1',0),Fixture) as server:
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    try:
        for case in cases:
            args=[browser,'--headless=new','--disable-background-networking','--no-first-run',
                  '--no-default-browser-check','--disable-extensions','--disable-sync',
                  '--user-data-dir='+tmp,'--dump-dom','--virtual-time-budget=1000',
                  f'http://127.0.0.1:{server.server_port}'+case]
            run=subprocess.run(args,capture_output=True,timeout=35,check=True)
            body=re.search(r'<body[^>]*>',run.stdout.decode('utf8','replace'))
            assert body and 'data-result="pass"' in body[0],(case,body and body[0])
            print('PASS Chromium JQJ-016',case)
    finally:
        server.shutdown()
        thread.join()
