"""NAS bridge: durable single writer, separate downloader and library mounts."""
import base64, ctypes, fcntl, hmac, json, os, re, shutil, sqlite3, subprocess, sys, time
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread, Lock, Event
from urllib.parse import unquote
import panel, secrets, hashlib, errno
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

def exchange(a,b,flag=2):
    fn=ctypes.CDLL(None,use_errno=True).renameat2
    if fn(-100,os.fsencode(a),-100,os.fsencode(b),flag):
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
        self.state,self.ssd,self.lib,self.tmp=self.check_paths(env)
        self.lock=(self.state/'writer.lock').open('a')
        fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        self.db=sqlite3.connect(self.state/'tasks.db',check_same_thread=False,isolation_level=None)
        self.db.row_factory=sqlite3.Row
        self.db.execute('CREATE TABLE IF NOT EXISTS tasks(h TEXT PRIMARY KEY,code TEXT,src TEXT,mode TEXT,phase TEXT,error TEXT)')
        self.catalog_lock=Lock()
        self.db.execute('CREATE INDEX IF NOT EXISTS tasks_code ON tasks(code)')
        self.db.execute('CREATE TABLE IF NOT EXISTS imports(h TEXT PRIMARY KEY,path TEXT,identity TEXT)')
        self.observed={}
        self.next_scan=0
        self.watch_info='等待首次检查'
        self.q=requests.Session()
        self.e=requests.Session()
        self.e.trust_env=False
        self.q.trust_env=False
        self.e.headers.update({'X-Emby-Token':env['EMBY_KEY']})

    @staticmethod
    def check_paths(cfg):
        from types import SimpleNamespace
        obj=SimpleNamespace()
        obj.state,obj.ssd,obj.lib,obj.tmp=[
            Path(cfg[k]).resolve(strict=True) for k in ('STATE','SSD','LIBRARY','SCRATCH')]
        if any(not x.is_dir() for x in (obj.state,obj.ssd,obj.lib,obj.tmp)):
            raise Stop('目录不存在')
        if any(x==obj.lib or obj.lib in x.parents or x in obj.lib.parents
               for x in (obj.state,obj.ssd,obj.tmp)):
            raise Stop('媒体库需独立目录')
        roots=(obj.state,obj.ssd,obj.tmp)
        if cfg.get('WATCH_DIR'):
            watch=Path(cfg['WATCH_DIR']).resolve(strict=True)
            if not watch.is_dir() or not os.access(watch,os.R_OK|os.X_OK):raise Stop('导入目录不可读')
            roots+=watch,obj.lib
        if any(a==b or a in b.parents or b in a.parents for i,a in enumerate(roots) for b in roots[i+1:]):
            raise Stop('导入、媒体库、缓存和下载目录不能相同或互相包含')
        if cfg.get('ALLOW_SHARED_DEVICE')!='yes' and any(x.stat().st_dev==obj.lib.stat().st_dev
                for x in (obj.ssd,obj.state,obj.tmp)): raise Stop('缓存和媒体盘不能同卷')
        return obj.state,obj.ssd,obj.lib,obj.tmp

    def emby(self,path,**kw):
        return remote(self.e,env['EMBY'].rstrip('/')+'/'+path,**kw)

    def catalog(self,cached):
        with self.catalog_lock:
            return self._catalog(cached)

    def _catalog(self,cached):
        if cached and time.monotonic()<getattr(self,'catalog_until',0):
            return self.catalog_items
        result=[]
        i=0
        while True:
            page=self.emby('Items',params=dict(Recursive='true',IncludeItemTypes='Movie,Video',
                Fields='Path,ProviderIds,Tags',StartIndex=i,Limit=500,EnableTotalRecordCount='true')).json()
            rows=page['Items']
            for row in rows:
                path=Path(row.get('Path') or '')
                values=(row.get('Name',''),path.stem,path.parent.name,*(row.get('ProviderIds') or {}).values())
                sources=[(x.get('Name',''),x.get('Path','')) for x in row.get('MediaSources') or []]
                result.append((row['Id'],values,sources,row.get('Tags') or []))
            i+=len(rows)
            if i>=page['TotalRecordCount']:break
            if not rows:raise Stop('Emby 分页不完整')
        self.catalog_items=result
        self.catalog_until=time.monotonic()+90
        return result

    def matches(self,code,cached=False):
        pattern=re.compile(r'(?<![A-Z0-9])'+code.replace('-',r'[-_ ]?')+r'(?![A-Z0-9])',re.I)
        ltx=re.compile(r'(?<![A-Z0-9])LTX(?![A-Z0-9])',re.I)
        hits=[]
        for item,values,sources,tags in self.catalog(cached):
            source_values=[str(name)+' '+str(path) for name,path in sources]
            if not any(pattern.search(str(v)) for v in (*values,*source_values)):continue
            tagged=any(ltx.search(str(v)) for v in (*values[:3],*tags,*source_values))
            hits.append(dict(id=item,name=values[0],ltx=tagged))
        return hits

    def status(self,code,refresh=False):
        hits=self.matches(code,not refresh)
        versions=set('LTX' if x['ltx'] else '普通版' for x in hits)
        if hits:
            ids=','.join(str(x['id']) for x in hits[:30])
            extra=self.emby('Items',params=dict(Ids=ids,StartIndex=0,Limit=30,Fields='MediaSources')).json()
            for item in extra['Items']:
                if str(item.get('Id')) not in ids.split(','):continue
                sources=item.get('MediaSources') or []
                if any(re.search(r'(?i)(?<![A-Z0-9])LTX(?![A-Z0-9])',str(x.get('Name'))+' '+str(x.get('Path'))) for x in sources):
                    if len(hits)==1 and len(sources)==1:versions.discard('普通版')
                    versions.add('LTX')
        owned=self.lib/code
        marker=owned/'.bridge'
        if marker.is_file() and not marker.is_symlink() and not owned.is_symlink():
            task=self.db.execute("SELECT src FROM tasks WHERE h=? AND code=? AND phase='done'",(marker.read_text(),code)).fetchone()
            if task and task['src']=='LTX':
                if len(hits)==1:versions.discard('普通版')
                versions.add('LTX')
        return dict(count=len(hits),versions=sorted(versions),ltx='LTX' in versions)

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
            if old and old['phase']=='cancelled' and old['code']==c:
                self.db.execute("DELETE FROM tasks WHERE h=? AND phase='cancelled'",(h,))
                old=None
            if old:
                if old['code']!=c: raise Stop('相同种子已关联其他番号')
                return dict(old)
            if self.db.execute("SELECT 1 FROM tasks WHERE code=? AND phase NOT IN ('done','cancelled','skipped')",(c,)).fetchone():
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
        temp=self.lib/('.bridge-'+('backup-' if t['mode']=='upgrade' else 'new-')+t['h'])
        if temp.is_symlink() or dest.is_symlink(): raise Stop('路径不可为符号链接')
        if t['mode'] in ('new','inbox') and self.matches(t['code']): raise Stop('下载期间已入库，停止写入')
        if t['mode']=='upgrade':
            if not self.upgradable(dest,t['code']): raise Stop('原目录已变更')
        elif dest.exists(): raise Stop('目标已存在')
        temp.mkdir(exist_ok=True)
        files={t['code']+video.suffix.lower():video}
        original=self.identity(video)
        if t['mode']=='inbox':self.local_file(t)
        files.update({name:meta/name for name in ['movie.nfo','poster.jpg','thumb.jpg','fanart.jpg']})
        if any(p.name not in {*files,'.bridge','.part'} or p.is_symlink() for p in temp.iterdir()):
            raise Stop('暂存目录存在意外内容')
        (temp/'.part').unlink(missing_ok=True)
        reserve=int(env.get('RESERVE_GIB','10'))*2**30
        sidecars=sum(p.stat().st_size for p in files.values() if p!=video)
        if shutil.disk_usage(temp).free<reserve+sidecars: raise Stop('目标盘空间不足')
        for name,source in files.items():
            out=temp/name
            if out.exists() and out.stat().st_size==source.stat().st_size: continue
            part=temp/'.part'
            with source.open('rb') as a,part.open('xb') as b:
                cloned=False
                if source==video and os.fstat(a.fileno()).st_dev==os.fstat(b.fileno()).st_dev:
                    try:
                        fcntl.ioctl(b.fileno(),0x40049409,a.fileno())  # Linux FICLONE
                        cloned=True
                    except OSError as ex:
                        if ex.errno not in (errno.EXDEV,errno.EOPNOTSUPP,errno.ENOTTY,errno.EINVAL,errno.ENOSYS):raise
                if not cloned:
                    if source==video and shutil.disk_usage(temp).free<reserve+sidecars+source.stat().st_size:
                        raise Stop('目标盘空间不足')
                    shutil.copyfileobj(a,b,4*1024**2)
                b.flush()
                os.fsync(b.fileno())
            if part.stat().st_size!=source.stat().st_size: raise Stop('写入长度异常')
            part.replace(out)
        if self.identity(video)!=original:
            (temp/next(iter(files))).unlink(missing_ok=True)
            raise Stop('源视频在写入期间变化，未入库')
        with (temp/'.bridge').open('w') as mark:
            mark.write(t['h'])
            mark.flush()
            os.fsync(mark.fileno())
        syncdir(temp)
        if t['mode']=='upgrade': exchange(temp,dest)
        else: exchange(temp,dest,1)  # RENAME_NOREPLACE
        syncdir(self.lib)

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
            if t['mode']=='inbox' and self.matches(t['code'],True):
                return 'skipped'
            video=self.local_file(t) if t['mode']=='inbox' else self.download(t)
            if not video: return 'waiting'
            self.publish(t,video,self.scrape(t))
            self.catalog_until=0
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
        self.catalog_until=0
        if t['mode']!='inbox' and env.get('REMOVE_QB_AFTER_IMPORT')=='yes':
            return 'cleanup'
        return 'done'

    @staticmethod
    def identity(path):
        st=path.stat()
        return f'{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}:{st.st_ctime_ns}'

    def local_file(self,t):
        record=self.db.execute('SELECT path,identity FROM imports WHERE h=?',(t['h'],)).fetchone()
        if not record or not env.get('WATCH_DIR'):raise Stop('未启用导入目录')
        path=Path(record['path'])
        if (not path.is_file() or path.resolve()!=path or
            not path.is_relative_to(Path(env['WATCH_DIR']).resolve()) or
            self.identity(path)!=record['identity']):raise Stop('源文件已移动或变化，请取消旧任务后重新扫描')
        return path

    def scan(self):
        root=Path(env['WATCH_DIR']).resolve(strict=True)
        if not root.is_dir() or not os.access(root,os.R_OK|os.X_OK):raise Stop('导入目录不可读')
        if any(root==x or root in x.parents or x in root.parents for x in (self.lib,self.state,self.ssd,self.tmp)):
            raise Stop('导入目录与工作目录重叠')
        seen={}
        pending=ignored=added=duplicates=errors=0
        now=time.monotonic()
        delay=int(env.get('WATCH_STABLE','120'))
        def unreadable(_):
            nonlocal errors
            errors+=1
        for folder,subdirs,names in os.walk(root,onerror=unreadable):
            subdirs[:]=[x for x in subdirs if not x.startswith('.') and not (Path(folder)/x).is_symlink()]
            for name in names:
                path=Path(folder)/name
                if name.startswith('.') or path.suffix.lower() not in ('.mp4','.mkv','.avi','.mov','.m4v','.ts','.wmv','.webm'):continue
                if re.search(r'(?i)(?:^|[_. -])(sample|trailer|partial|part|tmp)(?:[_. -]|$)',name):continue
                try:
                    if path.is_symlink() or not path.is_file() or path.resolve()!=path or not path.stat().st_size:continue
                    signature=self.identity(path)
                except OSError:
                    errors+=1
                    continue
                codes=set(re.findall(r'(?<![A-Z0-9])([A-Z]{2,12})[-_ ](\d{2,7})(?![A-Z0-9])',path.stem.upper()))
                if len(codes)!=1 or re.search(r'(?i)(?:^|[._ -])(?:cd|part|disc)\s*\d+',path.stem):
                    ignored+=1
                    continue
                code='-'.join(codes.pop())
                h=hashlib.sha256(('watch:'+str(path)+':'+signature).encode('utf8','surrogateescape')).hexdigest()
                first=self.observed.get(h,now)
                seen[h]=first
                if first==now or now-first<delay:
                    pending+=1
                    continue
                source='LTX' if re.search(r'(?i)(?<![a-z0-9])ltx(?![a-z0-9])',name) else 'JavDB'
                with gate:
                    if self.db.execute("SELECT 1 FROM tasks WHERE h=? OR (code=? AND phase!='cancelled') LIMIT 1",(h,code)).fetchone() or (self.lib/code).exists():
                        duplicates+=1
                        continue
                    self.db.execute('INSERT OR IGNORE INTO imports VALUES(?,?,?)',(h,str(path),signature))
                    self.db.execute("INSERT INTO tasks VALUES(?,?,?,'inbox','local','')",(h,code,source))
                    added+=1
        self.observed=seen
        self.watch_info=time.strftime('%H:%M:%S')+f' · 新增 {added} · 等待稳定 {pending} · 已处理或重复 {duplicates} · 番号不明或分卷 {ignored} · 不可读 {errors}'

    def cycle(self):
        if env.get('WATCH_DIR') and time.monotonic()>=self.next_scan:
            self.next_scan=time.monotonic()+int(env.get('WATCH_INTERVAL','60'))
            try:self.scan()
            except Exception as exc:self.watch_info=str(exc) if isinstance(exc,Stop) else '扫描失败：'+type(exc).__name__
        local_busy=False
        active=self.db.execute("SELECT COUNT(*) FROM tasks WHERE phase='waiting' AND error=''").fetchone()[0]
        for t in self.db.execute("SELECT * FROM tasks WHERE phase NOT IN ('done','cancelled','skipped') AND error='' ORDER BY mode='inbox',rowid").fetchall():
            if t['mode']=='inbox':
                if local_busy:continue
                local_busy=True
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
            wait=int(env.get('POLL','15'))
            if env.get('WATCH_DIR'):wait=min(wait,max(1,self.next_scan-time.monotonic()))
            self.wake.wait(wait)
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
        admin=self.path in ('/settings/read','/settings/save','/settings/retry','/settings/cancel')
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
            elif self.path=='/status':result=app.status(code_of(p['code']),p.get('refresh') is True)
            elif self.path=='/add': result=app.enqueue(p)
            elif self.path=='/tasks': result=[dict(x) for x in app.db.execute('SELECT * FROM tasks ORDER BY rowid DESC LIMIT 100')]
            elif self.path in ('/cancel','/settings/cancel'):
                result={'cancelled':app.db.execute("UPDATE tasks SET phase='cancelled' WHERE h=? AND error!='' AND phase IN ('queued','waiting','local')",(p['h'],)).rowcount}
            elif self.path in ('/retry','/settings/retry'):
                result={'retried':app.db.execute("UPDATE tasks SET error='' WHERE h=? AND error!='' AND phase!='cancelled'",(p['h'],)).rowcount}
            else: return self.send_error(404)
            if self.path.endswith('/retry'):app.wake.set()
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
