"""Interactive one-click bootstrap for the user's existing Windows/SSH deployment."""
import base64, ctypes as ct, getpass, hashlib, hmac, json, os, re, secrets, shlex
import subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import paramiko, requests

HERE=Path(__file__).resolve().parent
NAS='192.168.8.10'
URL='http://'+NAS+':8765'
HOSTKEY='SHA256:eC5zSBstP9YjlQEYJOGjj5XxVL/EZcKqyODkCmogzis'
CHROME=Path(os.getenv('ProgramFiles','C:/Program Files'))/'Google/Chrome/Application/chrome.exe'

def local_token():
    class Blob(ct.Structure):
        _fields_=[('cbData',ct.c_uint32),('pbData',ct.c_void_p)]
    paths=[HERE.parent/'nas-token.dpapi',Path('T:/EmbyNasBridge/nas-token.dpapi')]
    file=next((p for p in paths if p.is_file()),None)
    if not file: raise RuntimeError('没有找到本机 nas-token.dpapi，请在原电脑上运行')
    raw=bytes.fromhex(file.read_text().strip())
    buf=ct.create_string_buffer(raw)
    src=Blob(len(raw),ct.addressof(buf))
    out=Blob()
    if not ct.windll.crypt32.CryptUnprotectData(ct.byref(src),None,None,None,None,1,ct.byref(out)):
        raise RuntimeError('请使用原 Windows 用户运行')
    try:
        token=ct.string_at(out.pbData,out.cbData).decode('utf-16-le')
    finally:
        ct.memset(out.pbData,0,out.cbData)
        ct.windll.kernel32.LocalFree(ct.c_void_p(out.pbData))
    if not re.fullmatch('[0-9a-fA-F]{64}',token): raise RuntimeError('令牌格式不正确')
    return token

class Pin(paramiko.MissingHostKeyPolicy):
    def missing_host_key(self,client,host,key):
        if not hmac.compare_digest(key.fingerprint,HOSTKEY): raise RuntimeError('NAS 主机指纹变更')

def enable(token):
    password=getpass.getpass('NAS 登录密码 (wangzhendong)：')
    with paramiko.SSHClient() as ssh:
        ssh.set_missing_host_key_policy(Pin())
        ssh.connect(NAS,username='wangzhendong',password=password,allow_agent=False,look_for_keys=False,timeout=10)
        _,out,_=ssh.exec_command('systemctl is-enabled nasbridge.service')
        enabled=out.read().strip()==b'enabled'
        key='' if enabled else getpass.getpass('Emby API Key（仅首次输入，不是 Bridge 令牌）：')
        if not enabled and not re.fullmatch('[A-Za-z0-9_-]{32,256}',key): raise RuntimeError('Emby Key 格式错误')
        admin='' if enabled else getpass.getpass('新面板密码（12–128 位，英文数字及 _@.!+-）：')
        if not enabled and (not re.fullmatch('[A-Za-z0-9_@.!+-]{12,128}',admin) or admin in (key,token)):
            raise RuntimeError('请设置单独的面板密码')
        remote='/vol1/1000/MAIN-SSD/EmbyNasBridge/app'
        stage='release-'+secrets.token_hex(8)
        code=(HERE/'fnos_boot.py').read_text(encoding='utf8').split("if __name__==")[0]
        digest=hashlib.sha256()
        with ssh.open_sftp() as f:
            f.chdir(remote)
            f.mkdir(stage,0o700)
            for name in ('bridge.py','panel.py','panel.html','preview_mode.py','thunder.py'):
                data=(HERE/name).read_bytes()
                digest.update(data)
                target=stage+'/'+name
                with f.open(target,'wx') as w:w.write(data)
                with f.open(target,'rb') as w:
                    if w.read()!=data:raise RuntimeError('NAS 上传校验失败')
        prep=code+"\nprint(prepare_stage(base/'app'/"+repr(stage)+"))"
        _,out,_=ssh.exec_command('/usr/bin/python3 -I -B -c '+shlex.quote(prep),timeout=30)
        if out.read().decode().strip()!=digest.hexdigest():raise RuntimeError('暂存版本验证失败')
        code+="\nimport json\nprint('READY',flush=True)\nargs=json.loads(sys.stdin.readline())\n"
        if enabled:
            code+="upgrade("+repr(stage)+","+repr(digest.hexdigest())+")\n"
        else:
            code+="""
check()
stage=base/'app'/"""+repr(stage)+"""
live=base/'app/web-v04'
existing=live.exists()
if existing:exchange_release(stage,live)
else:stage.rename(live)
try:
    install(*args)
    activate()
    ready('http://192.168.8.10:8765/',live,release_hash(live))
except BaseException:
    if existing:exchange_release(stage,live)
    else:live.rename(stage)
    raise
"""
        inp,out,err=ssh.exec_command("sudo -k -S -p 'BRIDGE_AUTH:' /usr/bin/python3 -I -u -c "+shlex.quote(code),timeout=240)
        ch=out.channel
        deadline=time.monotonic()+30
        prompt=b''
        sent=False
        while not ch.recv_ready():
            if ch.recv_stderr_ready():
                prompt+=ch.recv_stderr(4096)
                if b'BRIDGE_AUTH:' in prompt:
                    if sent: raise RuntimeError('sudo 身份验证失败')
                    inp.write(password+'\n');inp.flush();sent=True;prompt=b''
            if ch.exit_status_ready() or time.monotonic()>deadline: raise RuntimeError('sudo 未就绪')
            time.sleep(.05)
        if out.readline().strip()!='READY': raise RuntimeError('NAS 进程未就绪')
        inp.write(json.dumps([token,key,admin])+'\n');inp.flush();ch.shutdown_write()
        result=out.read().decode()
        if ch.recv_exit_status()!=0:
            raise RuntimeError('请检查未完成任务、Emby Key 和 systemctl status nasbridge。若有未完成任务，处理完后重试。')
        _,check,_=ssh.exec_command('systemctl is-enabled nasbridge.service')
        if check.read().strip()!=b'enabled':raise RuntimeError('自启状态未确认')
        print('NAS: enabled，管理面板 http://192.168.8.10:8765/')

def render(port,secret,expiry):
    source=(HERE/'nas.user.js').read_text(encoding='utf8')
    bootstrap=r"""
if(location.hostname==='javdb.com'&&window.top===window&&Date.now()<EXPIRY&&!GM_getValue('paired:ID')){
  const local=path=>new Promise((resolve,reject)=>GM_xmlhttpRequest({
    url:'http://127.0.0.1:PORT/'+path,method:'POST',anonymous:true,redirect:'error',
    headers:{'X-Bridge-Setup':'ID'},timeout:5000,
    onload:r=>r.status===200?resolve(r.responseText):reject(),onerror:reject,ontimeout:reject
  }));
  try{
    const token=await local('pair');
    if(!/^[a-f0-9]{64}$/i.test(token))throw Error();
    await new Promise((ok,bad)=>GM_xmlhttpRequest({
      url:'BRIDGE/tasks',method:'POST',anonymous:true,redirect:'error',data:'{}',
      headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},timeout:15000,
      onload:r=>{try{if(r.status===200&&Array.isArray(JSON.parse(r.responseText)))return ok()}catch{}bad()},
      onerror:bad,ontimeout:bad
    }));
    GM_setValue('url','BRIDGE'); GM_setValue('token',token);
    if(GM_getValue('token')!==token)throw Error();
    await local('confirmed'); GM_setValue('paired:ID',true);
    alert('NAS 已配对，未提交下载。');
  }catch{alert('配对失败，请重新运行安装程序。')}
}
"""
    bootstrap=bootstrap.replace('EXPIRY',str(expiry)).replace('PORT',str(port)).replace('BRIDGE',URL).replace('ID',secret)
    return source.replace('// @connect      localhost','// @connect      localhost\n// @connect      127.0.0.1\n// @updateURL    none\n// @downloadURL  none').replace("'use strict';","'use strict';\n"+bootstrap,1)

def server(token):
    secret=secrets.token_hex(32)
    path='/'+secrets.token_hex(24)+'/nas.user.js'
    done=threading.Event()
    deadline=time.time()+300
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(4)
        def log_message(self,*args):pass
        def allowed(self):
            return time.time()<deadline and self.headers.get('Host')=='127.0.0.1:'+str(self.server.server_port)
        def answer(self,data,kind='text/plain'):
            raw=data.encode()
            self.send_response(200)
            self.send_header('Content-Type',kind+'; charset=utf-8')
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Content-Length',str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        def do_GET(self):
            if not self.allowed() or self.path!=path:return self.send_error(404)
            self.answer(render(self.server.server_port,secret,int(deadline*1000)),'application/javascript')
        def do_POST(self):
            if not self.allowed() or not hmac.compare_digest(self.headers.get('X-Bridge-Setup','').encode(),secret.encode()):
                return self.send_error(403)
            if self.path=='/pair' and not self.server.used:
                self.server.used=True
                return self.answer(token)
            if self.path=='/confirmed' and self.server.used:
                self.answer('ok');done.set();return
            self.send_error(410)
    http=HTTPServer(('127.0.0.1',0),Handler)
    http.used=False
    return http,path,done

def main():
    token=local_token()
    if not CHROME.exists():raise RuntimeError('Chrome 不存在')
    sess=requests.Session();sess.trust_env=False
    r=sess.post(URL+'/tasks',headers={'Authorization':'Bearer '+token},json={},timeout=10,allow_redirects=False)
    if r.status_code!=200 or not isinstance(r.json(),list):raise RuntimeError('Bridge 服务或令牌验证失败')
    print('本机令牌及 NAS API 验证成功')
    if sys.argv[1:]==['--check']:return
    if sys.argv[1:]!=['--browser-only']:
        if any(x["phase"] not in ("done","cancelled","skipped") for x in r.json()):raise RuntimeError("请先完成队列中的任务再升级")
        enable(token)
    http,path,done=server(token)
    with http:
        threading.Thread(target=http.serve_forever,daemon=True).start()
        try:
            subprocess.Popen([str(CHROME),'http://127.0.0.1:'+str(http.server_port)+path])
            input('请在 Chrome 篡改猴中点击安装/更新，完成后回此窗口按 Enter（5 分钟有效）：')
            subprocess.Popen([str(CHROME),'https://javdb.com/v/r37mpr'])
            if not done.wait(90): raise RuntimeError('未收到浏览器配对回执，请检查篡改猴是否允许运行用户脚本，然后重试')
            print('安装配对已确认。没有提交下载。')
        finally:http.shutdown()

if __name__=='__main__':
    try:main()
    except Exception as exc:
        print('失败：',str(exc) if isinstance(exc,RuntimeError) else type(exc).__name__)
        sys.exit(1)
