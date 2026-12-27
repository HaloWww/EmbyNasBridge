"""Authenticated pull queue for one local Thunder desktop agent."""
import hashlib,hmac,json,os,re,secrets,shutil,threading,time
from pathlib import Path

MAX=4*1024**2
VIDEO={'.mp4','.mkv','.avi','.mov','.wmv','.ts','.m4v','.webm'}
SUB={'.srt','.ass','.ssa','.vtt','.sub','.idx'}
def require(ok):
    if not ok:raise ValueError('invalid request')

class Thunder:
    def __init__(self,app,env):
        self.app=app
        self.env=env
        self.lock=threading.Lock()
        self.last=None
        key=app.state/'thunder.key'
        self.key=key.read_text().strip() if key.exists() else ''
        app.db.execute("""CREATE TABLE IF NOT EXISTS thunder_jobs(
            h TEXT PRIMARY KEY,nonce TEXT,tid TEXT DEFAULT '',files TEXT DEFAULT '',
            ready INTEGER DEFAULT 0,detail TEXT DEFAULT '',pct INTEGER DEFAULT 0)""")

        app.db.execute("""CREATE TABLE IF NOT EXISTS thunder_source(
            h TEXT PRIMARY KEY,uri TEXT,authorized INTEGER DEFAULT 0,ack INTEGER DEFAULT 0)""")

    def online(self):
        return self.last is not None and time.monotonic()-self.last<30

    def row(self,h):
        return self.app.db.execute('SELECT * FROM thunder_jobs WHERE h=?',(h,)).fetchone()

    def assign(self,h,ed=None):
        # Called only for freshly enqueued magnets, never during retries or recovery.
        if ed or (self.key and self.env.get('THUNDER_FIRST','yes')=='yes' and self.online()):
            self.app.db.execute('INSERT OR IGNORE INTO thunder_source(h,uri) VALUES(?,?)',(h,ed))
            self.app.db.execute('INSERT OR IGNORE INTO thunder_jobs(h,nonce) VALUES(?,?)',(h,secrets.token_hex(16)))

    def folder(self,h):
        require(re.fullmatch('[0-9a-f]{40}',h))
        root=self.app.ssd/'thunder'/h
        require(root.resolve()==root)
        return root

    def download(self,t,row,stop):
        if not row['ready']:
            if row['detail'].startswith('错误'):raise stop(row['detail'])
            msg=row['detail'] or '等待迅雷接单'
            self.app.note(t,msg if self.online() else '迅雷助手离线，保留任务等待恢复',row['pct'])
            return None
        folder=self.folder(t['h'])
        files=json.loads(row['files'])
        video=folder/next(f['name'] for f in files if Path(f['name']).suffix.lower() in VIDEO)
        self.app.qb_bundle=self.app.download_inventory(t,folder,video,files)
        return video

    def cleanup(self,t,row,dest,stop):
        h=t['h']
        db=self.app.db
        src=db.execute('SELECT * FROM thunder_source WHERE h=?',(h,)).fetchone()
        if not src or not row['ready'] or not row['tid']:raise stop('迅雷缺少下载凭据，保留副本')
        proof=db.execute('SELECT * FROM qb_copies WHERE h=?',(h,)).fetchone()
        receipt=db.execute('SELECT files FROM qb_manifest WHERE h=?',(h,)).fetchone()
        if not proof or not receipt:raise stop('缺少入库凭据，保留副本')
        bundle=json.loads(receipt[0])
        folder=self.folder(h)
        if not src['ack']:
            video=self.download(t,row,stop)
            if self.app.identity(video)!=proof['source']:raise stop('迅雷源文件变化，保留副本')
            self.app.check_download(t,dest,True)
            db.execute('UPDATE thunder_source SET authorized=? WHERE h=?',(int(time.time()),h))
            self.app.note(t,'等待迅雷确认清理专属下载目录')
            return 'cleanup'
        if src['ack']!=1:raise stop('迅雷清单不符或存在未导入附件，已保留副本')
        if folder.exists():
            for item in folder.iterdir():
                if (item.is_symlink() or not item.is_file() or
                        bundle['entries'].get(item.name)!=self.app.identity(item)):
                    raise stop('NAS 下载副本变化，停止清理')
            for name,sig in bundle['entries'].items():
                path=folder/name
                if path.parent!=folder or path.is_symlink():raise stop('副本路径不安全')
                if path.exists():
                    if self.app.identity(path)!=sig:raise stop('副本已变化，停止清理')
                    path.unlink()
            folder.rmdir()
        return 'done'

    def dispatch(self,p,data):
        db=self.app.db
        self.last=time.monotonic()
        if p['op']=='verify':
            require(len(data)==MAX and hashlib.sha256(data).hexdigest()==p['digest'])
            return dict(verified=True)
        if p['op']=='poll':
            pending=db.execute('''SELECT j.* FROM thunder_jobs j JOIN tasks t USING(h)
                JOIN thunder_source s USING(h) WHERE t.phase='cleanup' AND t.error=''
                AND s.ack=0 AND j.ready=1 AND s.authorized BETWEEN ? AND ? LIMIT 1''',
                (int(time.time())-45,int(time.time()))).fetchone()
            if pending:
                return dict(action='cleanup',h=pending['h'],nonce=pending['nonce'],
                            tid=pending['tid'],files=json.loads(pending['files']))
            row=db.execute("""SELECT j.* FROM thunder_jobs j JOIN tasks t USING(h)
                WHERE t.phase='waiting' AND t.error='' AND j.ready=0 ORDER BY t.rowid LIMIT 1""").fetchone()
            if not row:return {}
            src=db.execute('SELECT uri FROM thunder_source WHERE h=?',(row['h'],)).fetchone()
            return dict(h=row['h'],nonce=row['nonce'],tid=row['tid'],ed2k=src[0] if src else None)
        h=p['h']
        row=self.row(h)
        if p['op']=='cleaned':
            require(row and row['ready'] and p['tid']==row['tid'] and p['nonce']==row['nonce'])
            require(db.execute("SELECT 1 FROM tasks WHERE h=? AND phase='cleanup' AND error=''",(h,)).fetchone())
            require(db.execute('UPDATE thunder_source SET ack=? WHERE h=? AND authorized>0 AND ack=0',
                        (1 if p.get('deleted') is True else -1,h)).rowcount==1)
            self.app.wake.set()
            return {}
        require(row and not row['ready'] and row['nonce']==p['nonce'])
        require(db.execute("SELECT 1 FROM tasks WHERE h=? AND phase='waiting' AND error=''",(h,)).fetchone())
        tid=str(p.get('tid',''))
        require(not row['tid'] or tid==row['tid'])
        if p['op']=='error':
            db.execute("UPDATE thunder_jobs SET detail='错误：迅雷任务异常或文件不明确，请核对后重试' WHERE h=?",(h,))
            return {}
        require(re.fullmatch(r'[0-9]{1,24}',tid))
        if p['op']=='progress':
            pct=max(0,min(100,int(p['pct'])))
            if row['tid']!=tid or row['pct']!=pct or row['detail']!='迅雷下载中':
                db.execute("UPDATE thunder_jobs SET tid=?,detail='迅雷下载中',pct=? WHERE h=?",(tid,pct,h))
            return {}
        require(row['tid']==tid)
        folder=self.folder(h)
        if p['op']=='plan':
            files=p['files']
            require(1<=len(files)<=32)
            names=set()
            videos=0
            clean=[]
            for f in files:
                name,size=f['name'],f['size']
                ext=Path(name).suffix.lower()
                require(name and name==Path(name).name and not name.startswith('.') and
                        not re.search(r'[\\:\x00-\x1f]',name) and len(name.encode())<=240)
                require(name.casefold() not in names and ext in VIDEO|SUB)
                require(type(size)==int and 0<size<120*2**30)
                names.add(name.casefold())
                videos+=ext in VIDEO
                orig=f.get('original',name)
                require(orig in (name,'index.html'))
                clean.append(dict(name=name,size=size,progress=1,original=orig))
            require(videos==1)
            src=db.execute('SELECT uri FROM thunder_source WHERE h=?',(h,)).fetchone()
            if src and src[0]:
                from urllib.parse import unquote
                require(len(clean)==1 and clean[0]['size']==int(src[0].split('|')[3]))
                require(clean[0]['name']==unquote(src[0].split('|')[2]))
            else:require(all(f['name']==f['original'] for f in clean))
            raw=json.dumps(clean,sort_keys=True)
            require(not row['files'] or raw==row['files'])
            if not row['files']:
                require(not folder.exists())
                require(shutil.disk_usage(self.app.ssd).free>sum(f['size'] for f in clean)+int(self.env.get('SSD_RESERVE_GIB','20'))*2**30)
                db.execute("UPDATE thunder_jobs SET files=?,detail='迅雷回传至 NAS SSD',pct=0 WHERE h=?",(raw,h))
            folder.mkdir(mode=0o700,parents=True,exist_ok=True)
            return {}
        files=json.loads(row['files'])
        total=sum(f['size'] for f in files)
        pos=0
        for i,f in enumerate(files):
            dest=folder/f['name']
            require(not dest.is_symlink())
            if dest.exists():
                require(dest.is_file() and dest.stat().st_size==f['size'])
                pos+=f['size']
                continue
            temp=folder/('.part-'+str(i))
            require(not temp.is_symlink())
            offset=temp.stat().st_size if temp.exists() else 0
            require(offset<=f['size'])
            if data:
                require(p['op']=='chunk' and i==p['index'] and offset==p['offset'])
                require(len(data)==min(MAX,f['size']-offset))
                require(hashlib.sha256(data).hexdigest()==p['digest'])
                require(shutil.disk_usage(folder).free>len(data)+int(self.env.get('SSD_RESERVE_GIB','20'))*2**30)
                with temp.open('ab' if offset else 'xb') as w:
                    w.write(data)
                    w.flush()
                    os.fsync(w.fileno())
                offset+=len(data)
                data=None
                pct=(pos+offset)*100//total
                if pct!=row['pct']:db.execute('UPDATE thunder_jobs SET pct=? WHERE h=?',(pct,h))
            if offset<f['size']:return dict(index=i,offset=offset,size=min(MAX,f['size']-offset))
            os.rename(temp,dest)
            pos+=offset
        require(not data)
        if hasattr(os,'O_DIRECTORY'):
            fd=os.open(folder,os.O_DIRECTORY)
            try:os.fsync(fd)
            finally:os.close(fd)
        db.execute("UPDATE thunder_jobs SET ready=1,detail='迅雷回传已完成',pct=100 WHERE h=?",(h,))
        self.app.wake.set()
        return dict(done=True)

    def handle(self,api):
        status=400
        out={}
        try:
            n=int(api.headers.get('Content-Length',0))
            require(0<n<=MAX+32768)
            header=api.rfile.readline(min(n,32768))
            p=json.loads(header)
            require(len(self.key)==64 and hmac.compare_digest(self.key,p.pop('key','')))
            data=api.rfile.read(n-len(header))
            require(len(data)==n-len(header))
            with self.lock:out=self.dispatch(p,data)
            status=200
        except (ValueError,KeyError,TypeError,IndexError,OSError,AttributeError):pass
        body=json.dumps(out).encode()
        api.send_response(status)
        api.send_header('Content-Type','application/json')
        api.send_header('Content-Length',str(len(body)))
        api.end_headers()
        api.wfile.write(body)
