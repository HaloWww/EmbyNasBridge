"""NAS bridge: durable single writer, separate downloader and library mounts."""
import base64, ctypes, fcntl, hmac, json, os, re, shutil, sqlite3, subprocess, sys, time
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread, Lock, Event
from urllib.parse import unquote
import panel, secrets
from urllib.parse import urlsplit, parse_qs
from xml.etree import ElementTree
import requests

HOME = Path(__file__).resolve().parent
env = os.environ
gate = Lock()
class Stop(Exception): pass

def code_of(s):
    if not isinstance(s,str) or not re.fullmatch(r'[A-Z0-9]{2,18}(?:-[A-Z0-9]{1,12}){1,3}',s):
        raise Stop('番号格式无效')
    return s

def infohash(url):
    if not isinstance(url,str) or not url.startswith('magnet:?'):
        raise Stop('需要磁力链接')
    for xt in parse_qs(urlsplit(url).query).get('xt',[]):
        if xt.lower().startswith('urn:btih:'):
            v=xt[9:].upper()
            if re.fullmatch('[A-Z2-7]{32}',v): return base64.b32decode(v).hex()
            if re.fullmatch('[A-F0-9]{40}',v): return v.lower()
    raise Stop('仅支持 BTIH 或混合种子')

def exchange(a,b):
    fn=ctypes.CDLL(None,use_errno=True).renameat2
    if fn(-100,os.fsencode(a),-100,os.fsencode(b),2):
        raise OSError(ctypes.get_errno(),'renameat2')

def syncdir(p):
    fd=os.open(p,os.O_RDONLY|os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)

def remote(session,url,data=None,**args):
    r=session.request('POST' if data is not None else 'GET',url,data=data,
                      timeout=(5,30),allow_redirects=False,**args)
    if not 200<=r.status_code<300: raise Stop('接口 HTTP '+str(r.status_code))
    return r

class Bridge:
    def __init__(self):
        self.apply_lock=Lock()
        self.wake=Event()
        self.revision=secrets.token_hex(16)
        self.settings=panel.load(env)
        self.state,self.ssd,self.lib,self.stage,self.tmp=self.check_paths(env)
        self.lock=(self.state/'writer.lock').open('a')
        fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        self.db=sqlite3.connect(self.state/'tasks.db',check_same_thread=False,isolation_level=None)
        self.db.row_factory=sqlite3.Row
        self.db.execute('CREATE TABLE IF NOT EXISTS tasks(h TEXT PRIMARY KEY,code TEXT,src TEXT,mode TEXT,phase TEXT,error TEXT)')
        self.q=requests.Session()
        self.e=requests.Session()
        self.e.trust_env=False
        self.q.trust_env=False
        self.e.headers.update({'X-Emby-Token':env['EMBY_KEY']})

    @staticmethod
    def check_paths(cfg):
        from types import SimpleNamespace
        obj=SimpleNamespace()
        obj.state,obj.ssd,obj.lib,obj.stage,obj.tmp=[
            Path(cfg[k]).resolve(strict=True) for k in ('STATE','SSD','LIBRARY','STAGE','SCRATCH')]
        if any(not x.is_dir() for x in (obj.state,obj.ssd,obj.lib,obj.stage,obj.tmp)):
            raise Stop('目录不存在')
        if any(x==obj.lib or obj.lib in x.parents or x in obj.lib.parents
               for x in (obj.state,obj.ssd,obj.stage,obj.tmp)):
            raise Stop('媒体库需独立目录')
        roots=(obj.stage,obj.state,obj.ssd,obj.tmp)
        if any(a==b or a in b.parents or b in a.parents for i,a in enumerate(roots) for b in roots[i+1:]):
            raise Stop('暂存、状态和下载目录必须相互独立')
        if obj.stage.stat().st_dev!=obj.lib.stat().st_dev: raise Stop('暂存和媒体库需同卷')
        if cfg.get('ALLOW_SHARED_DEVICE')!='yes' and any(x.stat().st_dev==obj.lib.stat().st_dev
                for x in (obj.ssd,obj.state,obj.tmp)): raise Stop('缓存和媒体盘不能同卷')
        return obj.state,obj.ssd,obj.lib,obj.stage,obj.tmp

    def emby(self,path,**kw):
        return remote(self.e,env['EMBY'].rstrip('/')+'/'+path,**kw)

    def matches(self,code):
        pattern=re.compile(r'(?<![A-Z0-9])'+code.replace('-',r'[-_ ]?')+r'(?![A-Z0-9])',re.I)
        hits=[]
        i=0
        while True:
            result=self.emby('Items',params=dict(Recursive='true',IncludeItemTypes='Movie,Video',
                Fields='Path,ProviderIds',StartIndex=i,Limit=500,EnableTotalRecordCount='true')).json()
            rows=result['Items']
            for row in rows:
                values=[row.get('Name'),Path(row.get('Path') or '').stem,
                        *(row.get('ProviderIds') or {}).values()]
                if any(pattern.search(str(v)) for v in values):
                    hits.append({'id':row['Id'],'name':row['Name']})
            i+=len(rows)
            if i>=result['TotalRecordCount']: return hits
            if not rows: raise Stop('Emby 分页不完整')

    def target(self,t):
        return self.lib/(t['code']+(' - '+t['src']+'-'+t['h'][:10] if t['mode']=='version' else ''))

    def enqueue(self,p):
        c=code_of(p['code'])
        h=infohash(p['magnet'])
        mode=p.get('mode','new')
        if mode not in ('new','upgrade','version') or p['src'] not in ('LTX','JavDB'):
            raise Stop('来源或策略错误')
        if mode=='upgrade' and p['src']!='LTX': raise Stop('仅允许升级为 LTX')
        hits=self.matches(c)
        with gate:
            old=self.db.execute('SELECT * FROM tasks WHERE h=?',(h,)).fetchone()
            if old:
                if old['code']!=c: raise Stop('相同种子已关联其他番号')
                return dict(old)
            if self.db.execute("SELECT 1 FROM tasks WHERE code=? AND phase NOT IN ('done','cancelled')",(c,)).fetchone():
                raise Stop('同番号任务未结束，请检查任务列表')
            owned=self.lib/c
            if mode=='new' and (hits or owned.exists() or self.db.execute("SELECT 1 FROM tasks WHERE code=? AND phase='done'",(c,)).fetchone()):
                return dict(conflict=True,hits=hits[:5],upgrade=self.upgradable(owned,c))
            if mode=='upgrade' and not self.upgradable(owned,c): raise Stop('不可替换非托管目录')
            self.db.execute("INSERT INTO tasks VALUES(?,?,?,?,'queued','')",(h,c,p['src'],mode))
        return dict(h=h,phase='queued')

    def upgradable(self,path,code):
        marker=path/'.bridge'
        if path.is_symlink() or not marker.is_file() or marker.is_symlink(): return False
        return bool(self.db.execute("SELECT 1 FROM tasks WHERE code=? AND src='JavDB' AND mode='new' AND phase='done' AND h=?",
                        (code,marker.read_text())).fetchone())

    def qb(self,path,data=None,**kwargs):
        return remote(self.q,env['QB'].rstrip('/')+'/api/v2/'+path,data,**kwargs)

    def login(self):
        if getattr(self,'login_at',0)>time.monotonic(): return
        if env.get('QB_LOCAL')=='yes':
            if urlsplit(env['QB']).hostname not in ('127.0.0.1','::1'):
                raise Stop('QB_LOCAL requires loopback')
            if not self.qb('app/version').text.startswith('v'): raise Stop('qB API unavailable')
        elif self.qb('auth/login',dict(username=env['QB_USER'],password=env['QB_PASSWORD'])).text.strip()!='Ok.':
            raise Stop('qB 登录失败')
        self.login_at=time.monotonic()+120

    def download(self,t):
        h=t['h']
        self.login()
        root=env['QB_SSD'].rstrip('/')+'/'+h
        rows=self.qb('torrents/info',params={'hashes':h}).json()
        if not rows:
            if t['phase']!='queued': raise Stop('下载任务已被移除')
            if shutil.disk_usage(self.ssd).free<int(env.get('SSD_RESERVE_GIB','20'))*2**30:
                raise Stop('SSD 剩余空间不足')
            fields=dict(urls='magnet:?xt=urn:btih:'+h,savepath=root,
                     autoTMM='false',sequentialDownload='true',tags='nasbridge')
            if self.qb('torrents/add',{},files={k:(None,v) for k,v in fields.items()}).text.strip()!='Ok.':
                raise Stop('qB 拒绝添加')
            return
        row=rows[0]
        if row['hash'].lower()!=h or row['save_path'].rstrip('/')!=root or 'nasbridge' not in re.split(', *',row['tags']):
            raise Stop('已有同种子任务，拒绝接管')
        if row['state'] in ('error','missingFiles'): raise Stop('qB 文件异常')
        if row['progress']<1 or row['state'] not in ('uploading','stalledUP','pausedUP','stoppedUP','queuedUP','forcedUP'):
            return
        files=self.qb('torrents/files',params={'hash':h}).json()
        videos=[x for x in files if Path(x['name']).suffix.lower() in ('.mp4','.mkv','.avi','.mov','.m4v','.ts','.wmv','.webm')
                and not re.search(r'(?i)(?:^|[/_. -])(sample|trailer)(?:[_. -]|$)',x['name'])]
        if len(videos)!=1: raise Stop('不是单一主视频，请人工核对分卷或样片')
        f=videos[0]
        folder=self.ssd/h
        path=folder/f['name']
        if not path.is_relative_to(folder) or folder.resolve()!=folder or not path.resolve().is_relative_to(folder) or path.resolve()!=path:
            raise Stop('下载路径越界')
        if not path.is_file() or path.stat().st_size!=f['size'] or not f['size'] or f['progress']<1:
            raise Stop('下载文件大小或映射错误')
        return path

    def scrape(self,t):
        d=self.state/t['h']
        d.mkdir(exist_ok=True)
        if not (d/'ready').exists():
            cfg=d/'empty.toml'
            cfg.write_text('')
            proc=subprocess.run([sys.executable,str(HOME/'scrape_cli.py'),t['code'],'--config',str(cfg),
                '--flat','--overwrite','-o',str(d)],cwd=d,timeout=300,
                env={k:env[k] for k in ('PATH','JAVDB_COOKIE','LANG','VIRTUAL_ENV') if k in env} |
                dict(TMPDIR=str(self.tmp),HOME=str(d),BRIDGE_BADGE=t['src'],
                     PYTHONPATH=str(HOME/'.upstream')+os.pathsep+env.get('PYTHONPATH','')),
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            if proc.returncode: raise Stop('刮削失败，请检查 Cookie、访问及封面')
            if ElementTree.parse(d/'movie.nfo').findtext('id','').upper()!=t['code']:
                raise Stop('元数据番号不符')
            (d/'ready').touch()
        return d

    def publish(self,t,video,meta):
        dest=self.target(t)
        temp=self.stage/t['h']
        if temp.is_symlink() or dest.is_symlink(): raise Stop('路径不可为符号链接')
        if t['mode']=='new' and self.matches(t['code']): raise Stop('下载期间已入库，停止写入')
        if t['mode']=='upgrade':
            if not self.upgradable(dest,t['code']): raise Stop('原目录已变更')
        elif dest.exists(): raise Stop('目标已存在')
        temp.mkdir(exist_ok=True)
        files={t['code']+video.suffix.lower():video}
        files.update({name:meta/name for name in ['movie.nfo','poster.jpg','thumb.jpg','fanart.jpg']})
        if any(p.name not in {*files,'.bridge','.part'} or p.is_symlink() for p in temp.iterdir()):
            raise Stop('暂存目录存在意外内容')
        (temp/'.part').unlink(missing_ok=True)
        need=sum(p.stat().st_size for n,p in files.items() if not (temp/n).exists())
        if shutil.disk_usage(temp).free<need+int(env.get('RESERVE_GIB','10'))*2**30:
            raise Stop('目标盘空间不足')
        for name,source in files.items():
            out=temp/name
            if out.exists() and out.stat().st_size==source.stat().st_size: continue
            part=temp/'.part'
            with source.open('rb') as a,part.open('xb') as b:
                shutil.copyfileobj(a,b,4*1024**2)
                b.flush()
                os.fsync(b.fileno())
            if part.stat().st_size!=source.stat().st_size: raise Stop('写入长度异常')
            part.replace(out)
        with (temp/'.bridge').open('w') as mark:
            mark.write(t['h'])
            mark.flush()
            os.fsync(mark.fileno())
        syncdir(temp)
        if t['mode']=='upgrade': exchange(temp,dest)
        else: temp.rename(dest)
        syncdir(self.lib)
        syncdir(self.stage)

    def step(self,t):
        dest=self.target(t)
        mark=dest/'.bridge'
        if t['phase']=='cleanup':
            if not mark.is_file() or mark.read_text()!=t['h']: raise Stop('发布结果异常')
            self.login()
            rows=self.qb('torrents/info',params={'hashes':t['h']}).json()
            if rows:
                if not self.download(t): raise Stop('请先核对 qB 状态')
                self.qb('torrents/delete',dict(hashes=t['h'],deleteFiles='true'))
            return 'done'
        if not (mark.is_file() and mark.read_text()==t['h']):
            if t['phase']=='notify': raise Stop('已发布目录丢失')
            video=self.download(t)
            if not video: return 'waiting'
            self.publish(t,video,self.scrape(t))
        if t['phase']!='notify':
            self.db.execute("UPDATE tasks SET phase='notify' WHERE h=?",(t['h'],))
        self.emby('Library/Media/Updated',data=json.dumps({'Updates':[{
            'Path':env['EMBY_LIBRARY'].rstrip('/')+'/'+dest.name,
            'UpdateType':'Modified' if t['mode']=='upgrade' else 'Created'}]}),
            headers={'Content-Type':'application/json'})
        folder_id=env.get('EMBY_FOLDER_ID','')
        if folder_id:
            if not folder_id.isdecimal(): raise Stop('Invalid Emby folder ID')
            self.emby('Items/'+folder_id+'/Refresh',data={},params=dict(
                Recursive='false',MetadataRefreshMode='Default',ImageRefreshMode='Default',
                ReplaceAllMetadata='false',ReplaceAllImages='false'))
        for name in ('movie.nfo','thumb.jpg','fanart.jpg','poster.jpg','ready','empty.toml'):
            (self.state/t['h']/name).unlink(missing_ok=True)
        if env.get('REMOVE_QB_AFTER_IMPORT')=='yes':
            return 'cleanup'
        return 'done'

    def cycle(self):
        active=self.db.execute("SELECT COUNT(*) FROM tasks WHERE phase='waiting'").fetchone()[0]
        for t in self.db.execute("SELECT * FROM tasks WHERE phase!='done' AND error='' ORDER BY rowid").fetchall():
            if t['phase']=='queued':
                if active>=int(env.get('MAX_DOWNLOADS','1')): continue
                active+=1
            try:
                phase=self.step(t)
                if phase!=t['phase']: self.db.execute('UPDATE tasks SET phase=? WHERE h=?',(phase,t['h']))
            except Exception as e:
                self.login_at=0
                reason=str(e) if isinstance(e,Stop) else type(e).__name__
                self.db.execute('UPDATE tasks SET error=? WHERE h=?',(reason,t['h']))

    def run(self):
        while True:
            with self.apply_lock:
                self.cycle()
            self.wake.wait(int(env.get('POLL','15')))
            self.wake.clear()

class API(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def setup(self):
        super().setup()
        self.connection.settimeout(10)
    def do_GET(self):
        if self.path not in ('/','/settings'):return self.send_error(404)
        data=(HOME/'panel.html').read_bytes()
        self.send_response(200)
        self.send_header('Content-Type','text/html; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        admin=self.path in ('/settings/read','/settings/save')
        key=env.get('PANEL_KEY','') if admin else env['TOKEN']
        auth=self.headers.get('Authorization','')
        if admin:auth=unquote(auth)
        if not key or not hmac.compare_digest(auth.encode(),('Bearer '+key).encode()):
            return self.send_error(401)
        try:
            n=int(self.headers.get('Content-Length',0))
            if not 0<n<=32768: raise Stop('请求长度异常')
            p=json.loads(self.rfile.read(n))
            app=self.server.app
            if self.path=='/settings/read':result=panel.view(app,env)
            elif self.path=='/settings/save':result=panel.update(self.server,p,env,Stop)
            elif self.path=='/add': result=app.enqueue(p)
            elif self.path=='/tasks': result=[dict(x) for x in app.db.execute('SELECT * FROM tasks ORDER BY rowid DESC LIMIT 100')]
            elif self.path=='/cancel':
                result={'cancelled':app.db.execute("UPDATE tasks SET phase='cancelled' WHERE h=? AND error!='' AND phase IN ('queued','waiting')",(p['h'],)).rowcount}
            elif self.path=='/retry':
                result={'retried':app.db.execute("UPDATE tasks SET error='' WHERE h=? AND error!='' AND phase!='cancelled'",(p['h'],)).rowcount}
            else: return self.send_error(404)
            status=200
        except Exception as e:
            status=400
            result={'error':str(e) if isinstance(e,Stop) else type(e).__name__}
        data=json.dumps(result).encode()
        self.send_response(status)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)

if __name__=='__main__':
    if len(env['TOKEN'])<32 or not all(env[k] for k in ('QB','EMBY','EMBY_KEY','QB_SSD','EMBY_LIBRARY')):
        sys.exit('请填写独立密钥和配置')
    if env.get('QB_LOCAL')!='yes' and not (env.get('QB_USER') and env.get('QB_PASSWORD')):
        sys.exit('qB credentials missing')
    app=Bridge()
    server=HTTPServer((env.get('BIND','127.0.0.1'),int(env.get('PORT','8765'))),API)
    server.app=app
    Thread(target=server.app.run,daemon=True).start()
    while True:
        server.handle_request()
        if hasattr(server,'next_listener'):
            server.server_close()
            server=server.next_listener
