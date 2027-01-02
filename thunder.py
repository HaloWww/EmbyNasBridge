"""Authenticated pull queue for one local Thunder desktop agent."""
import ctypes,hashlib,hmac,json,os,re,secrets,shutil,stat,threading,time
from pathlib import Path
from contextlib import contextmanager

class WriterBusy(Exception):pass
class MergeError(ValueError):pass

MAX=4*1024**2
BATCH=8*MAX
VIDEO={'.mp4','.mkv','.avi','.mov','.wmv','.ts','.m4v','.webm','.iso','.m2ts','.mts','.vob','.flv','.rmvb','.mpg','.mpeg','.3gp','.asf','.m2v','.divx','.ogv','.mxf'}
SUB={'.srt','.ass','.ssa','.vtt','.sub','.idx'}
EMPTY_ED2K='错误：迅雷报告 ED2K 下载失败，已确认下载量为 0 字节'
CREATE_PENDING='错误：迅雷创建结果未确认，请核对迅雷。重试只复查原任务，不会重复创建'
def require(ok):
    if not ok:raise ValueError('invalid request')

def exchange(a,b,flag=2,dir_fd=-100):
    if os.name=='nt' and flag==1 and dir_fd==-100:
        return os.rename(a,b)  # Windows rename already rejects an existing target.
    fn=ctypes.CDLL(None,use_errno=True).renameat2
    if fn(dir_fd,os.fsencode(a),dir_fd,os.fsencode(b),flag):
        raise OSError(ctypes.get_errno(),'renameat2')


def ed2k_name(name,original,h):
    if original in (name,'index.html'):return True
    path=Path(name)
    bases=[path.stem]
    if not name.isascii():bases.append(h)
    return any(re.fullmatch(re.escape(base)+r'(?:\([1-9]\d{0,2}\))?'+re.escape(path.suffix),original) for base in bases)

def series(files):
    # Only accept a complete, ordered sequence of identically named MP4 or WMV parts.
    if not 2<=len(files)<=12:return None
    key=None
    for index,f in enumerate(files,1):
        m=re.fullmatch(r'([a-z0-9@_. -]*\d{2,9})([._ -])(?:0?([1-9])|(1[0-2]))([-_. ]C)?\.(mp4|wmv)',f['name'],re.I)
        if not m or int(m[3] or m[4])!=index:return None
        base=re.sub(r'^489155\.com@(?=FC2PPV-\d+$)','',m[1],flags=re.I)
        current=(base,m[2],m[5],m[6].lower())
        if key and key!=current:return None
        key=current
    return key[0]

def _mp4_probe(path):
    import subprocess
    keys='codec_type,codec_name,profile,width,height,pix_fmt,sample_rate,channels,channel_layout,time_base,extradata_hash,start_time,duration,nb_frames'
    probe=subprocess.check_output(['ffprobe','-v','error','-protocol_whitelist','file','-show_data_hash','sha256',
        '-show_entries','stream='+keys+':format=duration','-of','json',str(path)],timeout=60,stderr=subprocess.DEVNULL)
    return json.loads(probe)

def _merge_tracks(info):
    tracks=info['streams']
    require([s['codec_name'] for s in tracks] in (['h264','aac'],['hevc','aac']))
    for s in tracks:
        require(s.get('extradata_hash') and 0<float(s['duration'])<86400 and int(s['nb_frames'])>0)
    require(abs(float(tracks[0]['duration'])-float(tracks[1]['duration']))<1)
    return tracks

def streams(path):
    return _merge_tracks(_mp4_probe(path))

def _mp4_config(tracks):
    return [{k:v for k,v in s.items() if k not in ('start_time','duration','nb_frames')} for s in tracks]

def join_wmv(paths,out):
    """Remux ordered ASF parts without transcoding or dropping audio."""
    import subprocess,tempfile
    def probe(path):
        data=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_data_hash','sha256',
            '-show_entries','stream=codec_name,width,height,sample_rate,channels,extradata_hash:format=duration',
            '-of','json',str(path)],timeout=60,stderr=subprocess.DEVNULL))
        tracks=data['streams']
        require([s['codec_name'] for s in tracks]==['wmv2','wmav2'])
        duration=float(data['format']['duration'])
        require(0<duration<86400)
        return tracks,duration
    tracks,seconds=zip(*(probe(path) for path in paths))
    require(all(t==tracks[0] for t in tracks))
    with tempfile.TemporaryDirectory() as work:
        script=Path(work)/'concat.txt'
        with script.open('x',encoding='utf8') as f:
            for path in paths:
                require(path.is_absolute() and not any(c in str(path) for c in "'\r\n"))
                f.write("file '"+str(path)+"'\n")
        subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-n','-f','concat','-safe','0',
            '-protocol_whitelist','file','-i',str(script),'-map','0:v:0','-map','0:a:0','-c','copy',
            '-f','matroska',str(out)],timeout=7200,check=True,stderr=subprocess.DEVNULL)
    result,duration=probe(out)
    for a,b in zip(tracks[0],result):
        require(all(a.get(k)==b.get(k) for k in ('codec_name','width','height','sample_rate','channels')))
    require(abs(sum(seconds)-duration)<1 and out.stat().st_size>sum(p.stat().st_size for p in paths)*.90)
    return duration

def join_mp4(paths,out,scratch=None,reserve=0,*,probes=None):
    import subprocess,tempfile
    tracks=[streams(path) if probes is None else _merge_tracks(probes[path]) for path in paths]
    config=_mp4_config
    first=config(tracks[0])
    mixed=any(config(t)!=first for t in tracks)
    def ff(args,timeout=7200):
        subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-n',*args],
                       timeout=timeout,check=True,stderr=subprocess.DEVNULL)
    def same_length(a,b):
        return (int(a['nb_frames'])==int(b['nb_frames']) and
                abs(float(a['duration'])-float(b['duration']))<0.05)
    with tempfile.TemporaryDirectory(dir=scratch) as work:
        root=Path(work).resolve()
        inputs=list(paths)
        if mixed:
            # Permit only a timing difference. Compare short normalized headers,
            # never change the actual encoded video or its frame rate.
            if first[0]['codec_name']!='h264' or not re.fullmatch('1/[0-9]+',first[0]['time_base']):raise MergeError('分卷视频编码或时间基准不兼容')
            scale=first[0]['time_base'][2:]
            for i,(path,pair) in enumerate(zip(paths,tracks)):
                v,a=config(pair)
                if a!=first[1]:raise MergeError('第 %d 段音频参数不一致'%(i+1))
                if dict(v,time_base=first[0]['time_base'],extradata_hash=first[0]['extradata_hash'])!=first[0]:
                    raise MergeError('第 %d 段分辨率或视频编码不一致'%(i+1))
                sample=root/f'test{i}.mp4'
                ff(['-i',str(path),'-t','0.5','-map','0','-c','copy','-bsf:v',
                    'h264_metadata=tick_rate=60',str(sample)],60)
                digest=streams(sample)[0]['extradata_hash']
                if i==0:expected=digest
                if digest!=expected:raise MergeError('第 %d 段视频编码参数不兼容'%(i+1))
            for i,(path,pair) in enumerate(zip(paths,tracks)):
                if pair[0]['time_base']==first[0]['time_base']:continue
                if shutil.disk_usage(root).free<=path.stat().st_size*1.05+reserve:raise MergeError('状态盘可用空间不足以调整分卷时间基准')
                inputs[i]=root/f'scaled{i}.mp4'
                ff(['-i',str(path),'-map','0','-c','copy','-video_track_timescale',scale,str(inputs[i])])
                adjusted=streams(inputs[i])
                require(all(same_length(a,b) for a,b in zip(pair,adjusted)))
                require(config(adjusted)==[dict(config(pair)[0],time_base=first[0]['time_base']),first[1]])
        script=root/'concat.txt'
        cuts=[]
        with script.open('x',encoding='utf8') as f:
            for path,pair in zip(inputs,tracks):
                require(path.is_absolute() and not any(c in str(path) for c in "'\r\n"))
                f.write("file '"+str(path)+"'\n")
                # Allow for the next AAC priming packet without dropping it.
                starts=[float(s.get('start_time',0)) for s in pair]
                span=max(starts[0]+float(pair[0]['duration']),
                         starts[1]+float(pair[1]['duration'])+1024/int(pair[1]['sample_rate']))-min(starts)
                f.write('duration %.6f\n'%span)
                cuts.append((cuts[-1] if cuts else 0)+span)
        # avc3 carries parameter sets inline when frame rates change.
        ff(['-f','concat','-safe','0','-auto_convert',str(int(mixed)),'-protocol_whitelist','file',
            '-i',str(script),'-map','0','-c','copy',*(['-tag:v','avc3'] if mixed else []),'-f','mp4',str(out)])
    merged=streams(out)
    for i,s in enumerate(merged):
        require(int(s['nb_frames'])==sum(int(t[i]['nb_frames']) for t in tracks))
        require(abs(float(s['duration'])-sum(float(t[i]['duration']) for t in tracks))<1)
    require(config(merged)==first)
    for cut in cuts[:-1]:
        ff(['-ss',str(max(0,cut-1)),'-i',str(out),'-t','2','-fps_mode','passthrough',
            '-enc_time_base:v',merged[0]['time_base'],'-f','null','-'],90)
    return float(merged[0]['duration'])

EMPTY_MAGNET='错误：迅雷报告磁力下载失败，已确认下载量为 0 字节'

class Thunder:
    def __init__(self,app,env):
        self.app=app
        self.env=env
        self.lock=threading.Lock()
        self.committed=threading.Condition(self.lock)
        self.writer=threading.Lock()
        self.publication_turn=False
        self.inflight=threading.BoundedSemaphore(3)
        self.last=None
        self.worker_seen=None
        self.holds=set()
        self.space_plan=None
        # A poll response may be lost after Thunder creates the download. Never
        # lend a slot that this server has already offered, even after restart.
        app.db.execute("CREATE TABLE IF NOT EXISTS thunder_offers(h TEXT,nonce TEXT,PRIMARY KEY(h,nonce))")
        app.db.execute('CREATE TABLE IF NOT EXISTS thunder_variants(h TEXT PRIMARY KEY,nonce TEXT,tid TEXT,token TEXT,inventory TEXT)')
        app.db.execute('CREATE TRIGGER IF NOT EXISTS forget_variants AFTER DELETE ON tasks BEGIN DELETE FROM thunder_variants WHERE h=OLD.h; END')
        app.db.execute('CREATE TABLE IF NOT EXISTS thunder_creations(h TEXT PRIMARY KEY,nonce TEXT,stamp INTEGER)')
        self.hold_time=None
        self.worker_signal=threading.Event()
        self.agent_signal=threading.Event()
        app.db.execute("""CREATE TABLE IF NOT EXISTS thunder_space(
            h TEXT PRIMARY KEY,estimate INTEGER,received INTEGER DEFAULT 0,finished INTEGER DEFAULT 0)""")
        app.db.execute("CREATE TABLE IF NOT EXISTS thunder_separate(h TEXT PRIMARY KEY,inputs TEXT)")
        app.db.execute("""CREATE TABLE IF NOT EXISTS thunder_merges(
            h TEXT PRIMARY KEY,inputs TEXT,sig TEXT,duration REAL)""")
        app.db.execute("""CREATE TABLE IF NOT EXISTS thunder_merge_pending(
            h TEXT PRIMARY KEY,temp TEXT,inputs TEXT,sig TEXT,duration REAL)""")
        self.share=env.get('THUNDER_SMB_ROOT','')
        # Thunder allocates .xltd itself. Only old non-preallocating clients need holds.
        self.native_allocation=bool(self.share) and env.get('THUNDER_LEGACY_HOLDS')!='yes'
        self.local_dirty=True
        app.db.execute('CREATE TABLE IF NOT EXISTS thunder_local(h TEXT PRIMARY KEY,manifest TEXT)')
        self.offer=None
        self.leases={}
        self.fallback=set()
        key=app.state/'thunder.key'
        self.key=key.read_text().strip() if key.exists() else ''
        app.db.execute("""CREATE TABLE IF NOT EXISTS thunder_jobs(
            h TEXT PRIMARY KEY,nonce TEXT,tid TEXT DEFAULT '',files TEXT DEFAULT '',
            ready INTEGER DEFAULT 0,detail TEXT DEFAULT '',pct INTEGER DEFAULT 0)""")

        app.db.execute("""CREATE TABLE IF NOT EXISTS thunder_source(
            h TEXT PRIMARY KEY,uri TEXT,authorized INTEGER DEFAULT 0,ack INTEGER DEFAULT 0)""")

        # Failed native attempts survive a link replacement/reissue; keep the
        # old identity without copying a link, filename or credentials.
        app.db.execute("""CREATE TABLE IF NOT EXISTS thunder_retired_claims(
            h TEXT,nonce TEXT,tid TEXT,ed2k INTEGER,received INTEGER,reason TEXT,stamp INTEGER,
            PRIMARY KEY(h,nonce,tid))""")
        app.db.execute("""CREATE TABLE IF NOT EXISTS thunder_failure_observations(
            h TEXT,nonce TEXT,tid TEXT,scope TEXT,status TEXT,received INTEGER,observed INTEGER,
            PRIMARY KEY(h,nonce,tid))""")

        # Existing jobs without a route keep their original SSD location across upgrades.
        app.db.execute("""CREATE TABLE IF NOT EXISTS thunder_targets(
            h TEXT PRIMARY KEY,parent TEXT,dev TEXT,ino TEXT)""")
        app.db.execute("""CREATE TABLE IF NOT EXISTS thunder_parts(
            h TEXT,idx INTEGER,sig TEXT,PRIMARY KEY(h,idx))""")
        self.samples={}
        self.next_rank=0
        self.slow_client=None
        self.control_seen=None
        self.switch_agent=None
        app.db.execute("""CREATE TABLE IF NOT EXISTS thunder_deletions(
            h TEXT,nonce TEXT,tid TEXT,code TEXT,ed2k INTEGER,historical INTEGER,token TEXT UNIQUE,
            state TEXT,stamp INTEGER,PRIMARY KEY(h,nonce,tid))""")
        app.db.execute("CREATE INDEX IF NOT EXISTS thunder_deletion_state ON thunder_deletions(state,stamp)")
        app.db.execute("CREATE TABLE IF NOT EXISTS thunder_sizes(h TEXT PRIMARY KEY,bytes INTEGER,kind TEXT)")
        app.db.execute("CREATE TABLE IF NOT EXISTS thunder_link_history(code TEXT,h TEXT,bytes INTEGER,PRIMARY KEY(code,h))")
        self.next_pause=0
        app.db.execute("""CREATE TABLE IF NOT EXISTS thunder_pauses(
            h TEXT PRIMARY KEY,nonce TEXT NOT NULL,tid TEXT NOT NULL,state TEXT NOT NULL,
            stamp INTEGER NOT NULL,replacement TEXT,token TEXT)""")
        self.multi_pause=False
        self.pause_retry={}
        if 'requested' not in {r[1] for r in app.db.execute('PRAGMA table_info(thunder_pauses)')}:
            app.db.execute('ALTER TABLE thunder_pauses ADD COLUMN requested INTEGER NOT NULL DEFAULT 0')
        # Manual pauses must be reconfirmed by the client after a restart.
        app.db.execute("DELETE FROM thunder_pauses WHERE state='manual'")
        self.recheck_at={}
        # One durable decision per download. A lost HTTP reply must never
        # authorize another delete. Existing task times and sources stay intact.
        app.db.execute("""CREATE TABLE IF NOT EXISTS thunder_yields(
            id INTEGER PRIMARY KEY,h TEXT UNIQUE,nonce TEXT,tid TEXT,permit TEXT,
            state TEXT,tail INTEGER,stamp INTEGER,confirmed INTEGER NOT NULL DEFAULT 0)""")
        if 'confirmed' not in {r[1] for r in app.db.execute('PRAGMA table_info(thunder_yields)')}:
            app.db.execute('ALTER TABLE thunder_yields ADD COLUMN confirmed INTEGER NOT NULL DEFAULT 0')
        # Keep the last byte count reported before granting deletion, even
        # across restarts or a deferred check for leftovers. Legacy permits
        # have no such observation and must not be mistaken for zero bytes.
        if 'permit_received' not in {r[1] for r in app.db.execute('PRAGMA table_info(thunder_yields)')}:
            app.db.execute('ALTER TABLE thunder_yields ADD COLUMN permit_received INTEGER')
        if 'moves' not in {r[1] for r in app.db.execute('PRAGMA table_info(thunder_yields)')}:
            # A completed move is logged once. Status messages on restart are
            # not moves. Older logs may have rolled off the 2,000-event window.
            app.db.execute('SAVEPOINT migrate_moves')
            try:
                app.db.execute('ALTER TABLE thunder_yields ADD COLUMN moves INTEGER NOT NULL DEFAULT 0')
                app.db.execute("UPDATE thunder_yields SET moves=1 WHERE state='moved'")
                if app.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='events'").fetchone():
                    app.db.execute("""UPDATE thunder_yields SET moves=max(moves,(
                        SELECT count(*) FROM events e WHERE e.h=thunder_yields.h
                        AND e.detail LIKE '持续低速，迅雷已清理临时文件%'))""")
            except BaseException:
                app.db.execute('ROLLBACK TO migrate_moves')
                raise
            finally:app.db.execute('RELEASE migrate_moves')
        app.db.execute('CREATE INDEX IF NOT EXISTS thunder_yield_state ON thunder_yields(state,confirmed)')
        app.db.execute("""CREATE TRIGGER IF NOT EXISTS thunder_move_tail AFTER UPDATE OF state ON thunder_yields
            WHEN OLD.state='issued' AND NEW.state='moved' BEGIN
            UPDATE thunder_jobs SET tid='',nonce=lower(hex(randomblob(16))),pct=0,detail=''
                WHERE h=NEW.h AND nonce=NEW.nonce AND tid=NEW.tid AND ready=0 AND files='';
            SELECT CASE WHEN changes()!=1 THEN RAISE(ABORT,'stale download') END;
            UPDATE thunder_space SET received=0 WHERE h=NEW.h AND finished=0;
            SELECT CASE WHEN changes()!=1 THEN RAISE(ABORT,'finished download') END;
            UPDATE tasks SET phase='queued' WHERE h=NEW.h AND phase='waiting' AND error='';
            SELECT CASE WHEN changes()!=1 THEN RAISE(ABORT,'inactive download') END;
            END""")

    def slow_policy(self):
        return (int(self.env.get('SLOW_MINUTES','10'))*60,
                int(self.env.get('SLOW_KIB','200'))*1024,int(self.env.get('MAX_DOWNLOADS','1')),
                self.env.get('SLOW_REQUEUE')=='yes',
                int(self.env.get('HIGH_PROGRESS_PCT','90')),
                int(self.env.get('HIGH_PROGRESS_MINUTES','30'))*60)

    @staticmethod
    def slow_wait(policy,received,total,moves=0):
        # Zero-byte attempts still free a slot promptly. Once the same link
        # has moved twice, give a progressing retry 2x, 4x, then 8x grace.
        wait=policy[0]
        if received and moves>=2:wait*=1<<min(3,moves-1)
        if total and received*100>total*policy[4]:wait=max(wait,policy[5])
        return wait

    @staticmethod
    def guard_rate(policy):
        return max(1,min(8192,policy[1]//10))

    @classmethod
    def guard_floor(cls,total,policy,moves):
        # At 8 KiB/s a 24-minute retry only reaches 11.25 MiB.
        # After three moves two minutes' worth of progress is sufficient.
        floor=min(32*2**20,(total+99)//100)
        return min(floor,120*cls.guard_rate(policy)) if moves>=3 else floor

    def guard_progress(self,v,now,policy):
        # Measure whole minutes, then rank the active samples together.
        # Updating just the reporting row can leave every lane protected.
        if not policy[3] or not v['eligible'] or not v['total']:return
        span=now-v['watch_at']
        if span>=60:
            rate=(v['last']-v['watch_bytes'])/span
            v.update(watch_at=now,watch_bytes=v['last'])
            # A single burst should not evict a protected download. Two
            # consecutive fast minutes free its place for a slower retry;
            # a later stall must not reclaim it with the old fast sample.
            v['fast_windows']=min(2,v['fast_windows']+1) if rate>=policy[1] else 0
            if v['fast_windows']>=2:v['advancing']=None
            elif rate>=self.guard_rate(policy):v['advancing']=now
        ranked=sorted(((s['rank_bytes']/s['total'],key) for key,s in self.samples.items()
                       if s['eligible'] and s['total'] and s['identity'][2]==policy
                       and s['advancing'] is not None and 0<=now-s['advancing']<90
                       and 0<=now-s['seen']<=25 and s['last']>=self.guard_floor(s['total'],policy,s['moves'])),
                      reverse=True)[:max(0,policy[2]-1)]
        winners={key for _,key in ranked}
        for key,s in self.samples.items():
            if s['guarding'] and key not in winners:
                s.update(guarding=False,start=now)
                # A different download displaced this one. Do not expose
                # negative elapsed time or let an old sample grant a permit.
                if s['at']<now:s['rate']=None
        for key in winners:self.samples[key]['guarding']=True

    @staticmethod
    def hold_size(size):
        return size+max(16*2**20,size//100)

    def local_free(self):
        root=self.local_root()
        floor=int(self.env.get('SSD_RESERVE_GIB','20'))*2**30
        # Leave room on the SMB quota for torrent metadata, allocation rounding
        # and concurrent writes even when the host SSD has ample free space.
        usage=shutil.disk_usage(root)
        margin=min(2*2**30,usage.total//40)
        return min(max(0,usage.free-margin)+floor,shutil.disk_usage(root.parent.parent).free)

    def outstanding(self,h,size,received):
        """Only charge bytes that are not already backed by the local SSD."""
        remaining=max(0,size-received)
        if not self.share or not remaining or not re.fullmatch('[0-9a-f]{40}',h):
            return remaining
        try:
            root=self.local_root()
            folder=root/h
            dev=root.stat().st_dev
            if not stat.S_ISDIR(folder.lstat().st_mode):return remaining
            # Count one preallocated video, even when the reported torrent
            # total also includes nested ads. Never credit their bytes.
            pending=[folder]
            torrent_parent=part_parent=None
            allocated=0
            partial=False
            count=0
            while pending:
                parent=pending.pop()
                with os.scandir(parent) as entries:
                    for entry in entries:
                        count+=1
                        if count>128:return remaining
                        st=entry.stat(follow_symlinks=False)
                        if st.st_dev!=dev or stat.S_ISLNK(st.st_mode):return remaining
                        if stat.S_ISDIR(st.st_mode):
                            if len(parent.relative_to(folder).parts)>=3:return remaining
                            pending.append(Path(entry.path))
                        elif entry.name.lower()==h+'.torrent' and stat.S_ISREG(st.st_mode):
                            if torrent_parent is not None:return remaining
                            torrent_parent=parent
                        elif entry.name.lower().endswith('.xltd'):
                            if part_parent is not None or not stat.S_ISREG(st.st_mode) or st.st_nlink!=1:return remaining
                            part_parent=parent
                            if not size<=st.st_size<=size+4095:
                                if not (entry.name.lower().endswith('.bt.xltd') and
                                        Path(entry.name[:-8]).suffix.lower() in VIDEO and
                                        size*9<=st.st_size*10<size*10):return remaining
                                partial=True
                            allocated=min(size,st.st_size,st.st_blocks*512)
            if partial and part_parent!=torrent_parent:return remaining
            return max(0,size-max(received,allocated))
        except (OSError,ValueError,RuntimeError):
            return remaining

    def slot_count(self):
        # A missed heartbeat never frees a slot. Keep the disk allocation for
        # paused downloads too, so there is room to finish after resuming.
        return self.app.db.execute("""SELECT count(*) FROM tasks
            LEFT JOIN thunder_yields y USING(h) LEFT JOIN thunder_jobs j USING(h)
            LEFT JOIN thunder_space s USING(h)
            LEFT JOIN thunder_pauses p ON p.h=j.h AND p.tid=j.tid AND p.nonce=j.nonce
            WHERE phase='waiting' AND error='' AND coalesce(y.confirmed,0)=0
            AND coalesce(j.ready,0)=0 AND coalesce(s.finished,0)=0
            AND (coalesce(p.state,'') NOT IN ('manual','paused')
            OR (p.state='manual' AND p.replacement='link-switch' AND p.stamp>unixepoch()-40))""").fetchone()[0]

    def pause_choice(self,now,checking=None,manual=None):
        db=self.app.db
        limit=int(self.env.get('MAX_DOWNLOADS','1'))
        if not self.online():return
        if not manual and (self.env.get('SLOW_REQUEUE')=='yes' or self.env.get('AUTO_PAUSE')!='yes' or now<self.next_pause):return
        parked=db.execute("SELECT count(*) FROM thunder_pauses WHERE state='paused'").fetchone()[0]
        if parked and (not self.multi_pause or parked>=limit):return
        if db.execute("SELECT 1 FROM thunder_yields WHERE state='issued' AND confirmed=0").fetchone():return
        # Never preempt for a recycled task. Keep all lanes busy if there
        # are only old items, and service new arrivals in submission order.
        new=db.execute("""SELECT t.h,b.estimate FROM tasks t JOIN thunder_jobs j USING(h)
            JOIN thunder_source s USING(h) JOIN thunder_space b USING(h)
            WHERE t.phase='queued' AND t.error='' AND j.tid='' AND j.ready=0 AND j.files=''
            AND j.detail NOT LIKE '错误%' AND b.finished=0 AND b.received=0 AND s.ack=0 AND s.authorized=0
            AND NOT EXISTS(SELECT 1 FROM thunder_yields y WHERE y.h=t.h AND (?=0 OR y.state!='moved'))
            ORDER BY EXISTS(SELECT 1 FROM thunder_yields y WHERE y.h=t.h),t.rowid LIMIT 1""",(int(bool(manual)),)).fetchone()
        if not new or not new['estimate'] or self.slot_count()!=limit:return
        rows=db.execute("""SELECT t.h,t.code,j.nonce,j.tid,b.received,b.estimate,j.pct,p.state,
            EXISTS(SELECT 1 FROM thunder_failure_observations f WHERE f.h=j.h AND f.nonce=j.nonce
                   AND f.tid=j.tid AND f.status='wait' AND f.observed BETWEEN unixepoch()-240 AND unixepoch()) AS waiting
            FROM tasks t JOIN thunder_jobs j USING(h) JOIN thunder_space b USING(h)
            LEFT JOIN thunder_pauses p ON p.h=j.h
            WHERE t.phase='waiting' AND t.error='' AND j.ready=0 AND b.finished=0
            AND NOT EXISTS(SELECT 1 FROM thunder_yields y WHERE y.h=t.h AND y.confirmed=1)
            ORDER BY t.rowid""").fetchall()
        if self.share and not self.native_allocation:
            remaining=sum(self.outstanding(r['h'],r['estimate'] or 8*2**30,r['received']) for r in rows)
            try:budget=self.local_free()-int(self.env.get('SSD_RESERVE_GIB','20'))*2**30
            except (OSError,RuntimeError,ValueError):return
            if remaining+self.hold_size(new['estimate'])>budget:return
        ranked=[]
        policy=self.slow_policy()
        for r in rows:
            if r['state'] in ('manual','paused'):continue
            if manual and r['h']!=manual:continue
            v=self.samples.get(r['h'])
            if not v and r['waiting']:continue
            checking_request=r['state']=='request' and r['h']==checking
            if ((r['state'] and not checking_request) or not r['tid'] or r['pct']>=100 or not v or v['rate'] is None
                    or v['identity'][:2]!=(r['nonce'],r['tid']) or v['last']<r['received']
                    or not 0<=now-v['seen']<=20 or now-v['at']>20):return
            if not manual:
                if self.pause_retry.get(r['h'],0)>now or v['rate']>=policy[1]:continue
                if r['pct']>=policy[4] and now-v['start']<policy[5]:continue
                # Give each newcomer time to connect before lending another slot.
                if parked and now-v['start']<policy[0]:continue
            ranked.append((v['rate'],r))
        if not ranked:return
        # Prefer lower completion ratios for tied speeds.
        _,slow=min(ranked,key=lambda x:(x[0],x[1]['pct']))
        return slow,new['h']

    def manual_yield(self,h,tid,stop):
        with self.lock:
            now=time.monotonic()
            if self.control_seen is None or now-self.control_seen>=30 or not self.online():
                raise stop('迅雷或暂停控制器离线')
            db=self.app.db
            if db.execute("SELECT 1 FROM thunder_pauses WHERE state NOT IN ('manual','paused')").fetchone():
                raise stop('正在核对另一条任务，请稍后再试')
            choice=self.pause_choice(now,manual=h)
            if not choice or choice[0]['h']!=h or choice[0]['tid']!=tid:
                raise stop('无法让位，请检查任务是否正在下载、名额是否已满、是否有候补及剩余空间')
            row,replacement=choice
            db.execute("""INSERT INTO thunder_pauses(h,nonce,tid,state,stamp,replacement,token,requested)
                VALUES(?,?,?,'request',?,?,?,1)""",(h,row['nonce'],tid,int(time.time()),replacement,secrets.token_hex(16)))
            self.app.note(row,'已申请手动让位，正在核对迅雷任务')
            return dict(requested=True)

    def space_backfill(self,now):
        """Lend one never-started slot; no download or file is cancelled or moved."""
        plan=self.space_plan
        if not self.share or not plan or not 0<=now-plan[0]<=12:return
        _,budget,blocked=plan
        db=self.app.db
        try:
            root=self.local_root()
            floor=int(self.env.get('SSD_RESERVE_GIB','20'))*2**30
            budget=min(budget,self.local_free()-floor)
        except (OSError,ValueError,RuntimeError):return
        if budget<=0:return
        pristine=""" FROM tasks t JOIN thunder_jobs j USING(h) JOIN thunder_space s USING(h)
            JOIN thunder_source src USING(h) WHERE t.error='' AND j.tid='' AND j.files=''
            AND j.ready=0 AND j.pct=0 AND s.received=0 AND s.finished=0 AND src.ack=0 AND src.authorized=0
            AND NOT EXISTS(SELECT 1 FROM thunder_pauses p WHERE p.h=t.h)
            AND NOT EXISTS(SELECT 1 FROM thunder_yields y WHERE y.h=t.h)
            AND NOT EXISTS(SELECT 1 FROM thunder_offers o WHERE o.h=t.h AND o.nonce=j.nonce) """
        candidate=db.execute("SELECT t.h"+pristine+""" AND t.phase='queued' AND j.detail NOT LIKE '错误%'
            AND s.estimate>0 AND s.estimate+max(16777216,s.estimate/100)<=?
            ORDER BY t.rowid LIMIT 1""",(budget,)).fetchone()
        if not candidate:return
        # Local reservations always create the hash directory BEFORE offering
        # a job. For older versions without an offer record, refuse to park any
        # job with a directory (also symlinks), stale/partial hold or live lease.
        for row in db.execute("SELECT t.h,j.nonce,s.estimate"+pristine+"""
                AND t.phase='waiting' AND j.detail=? ORDER BY t.rowid DESC""",
                ('迅雷下载盘可用空间不足，等待释放',)).fetchall():
            h,nonce,size=row
            if (h not in blocked or h in self.holds or h in self.leases or h==self.offer
                    or not re.fullmatch('[0-9a-f]{40}',h) or not size or self.hold_size(size)<=budget):continue
            if not root.is_dir():return
            try:
                for path in (root/h,root/'.bridge-space'/(h+'.hold')):
                    try:path.lstat()
                    except FileNotFoundError:continue
                    break
                else:
                    if db.execute("UPDATE tasks SET phase='queued' WHERE h=? AND phase='waiting' AND error=''",(h,)).rowcount:
                        self.space_plan=None
                        return candidate[0]
            except OSError:return

    def admissions(self,limit):
        # A confirmed pause lends one slot to exactly one fresh job. As soon
        # as any other slot opens, reserve it for the original claim first.
        with self.lock:
            db=self.app.db
            active=self.slot_count()
            parked=db.execute("""SELECT p.*,t.phase,t.error FROM thunder_pauses p
                LEFT JOIN tasks t ON t.h=p.replacement WHERE p.state!='manual'
                ORDER BY p.state!='paused' DESC,(t.phase='queued' AND t.error='') DESC,p.stamp,p.rowid LIMIT 1""").fetchone()
            if parked and parked['state']=='paused':
                if active<limit:
                    if (parked['phase']=='queued' and not parked['error'] and limit-active==1
                            and (parked['requested'] or (self.env.get('AUTO_PAUSE')=='yes' and self.env.get('SLOW_REQUEUE')!='yes'))
                            and time.time()-parked['stamp']<90):
                        return active,parked['replacement'],True
                    db.execute("UPDATE thunder_pauses SET state='resume',stamp=? WHERE h=? AND state='paused'",
                               (int(time.time()),parked['h']))
                    active+=1
            if active==limit and not parked and not self.native_allocation and self.online():
                first=self.space_backfill(time.monotonic())
                if first:return active-1,first,True
            if active<limit and self.env.get('AUTO_PAUSE')=='yes' and self.env.get('SLOW_REQUEUE')!='yes':
                # A manually paused job or a natural completion may already
                # have freed the needed slot. A new task can use it directly.
                first=db.execute("""SELECT t.h FROM tasks t JOIN thunder_jobs j USING(h)
                    LEFT JOIN thunder_yields y USING(h) WHERE phase='queued' AND error=''
                    AND y.h IS NULL AND j.tid='' ORDER BY t.rowid LIMIT 1""").fetchone()
                if first:return active,first[0],False
            return active,None,False

    def control(self,p,now,*,observed=False):
        # Separate authenticated controller. It never receives a URL or a
        # delete command and cannot mark the agent online by polling.
        if not observed:
            self.control_seen=now
            self.multi_pause=p.get('multiPause') is True
        db=self.app.db
        item=db.execute("""SELECT p.*,t.code FROM thunder_pauses p JOIN tasks t USING(h)
            JOIN thunder_jobs j USING(h) JOIN thunder_space b USING(h)
            WHERE p.state NOT IN ('manual','paused') AND p.tid=j.tid AND p.nonce=j.nonce AND t.error=''
            AND t.phase='waiting' AND j.ready=0 AND j.files='' AND b.finished=0 LIMIT 1""").fetchone()
        if p.get('result'):
            if not item or any(p.get(k)!=item[k] for k in ('h','token','tid','nonce')):return {}
            if p['result']=='check':
                if item['state']=='resume':return dict(proceed=True)
                if item['state']!='request' or not 0<=time.time()-item['stamp']<15:return {}
                if item['replacement']!='link-switch':
                    choice=self.pause_choice(now,checking=item['h'],manual=item['h'] if item['requested'] else None)
                    if not choice or choice[0]['h']!=item['h'] or choice[1]!=item['replacement']:return dict(proceed=False)
                db.execute("UPDATE thunder_pauses SET state='armed' WHERE h=? AND state='request'",(item['h'],))
                return dict(proceed=True)
            if p['result']=='paused' and item['state']=='armed':
                state='manual' if item['replacement']=='link-switch' else 'paused'
                db.execute("UPDATE thunder_pauses SET state=?,stamp=? WHERE h=?",(state,int(time.time()),item['h']))
                self.samples.pop(item['h'],None)
                self.next_pause=now+60
                self.app.note(item,'已确认迅雷暂停，保留原任务和断点')
            elif p['result']=='running' and item['state']=='resume':
                db.execute("DELETE FROM thunder_pauses WHERE h=?",(item['h'],))
                self.next_pause=now+60
                self.app.note(item,'已恢复原迅雷任务，继续下载')
            elif p['result']=='refused' and item['state'] in ('request','armed'):
                db.execute("DELETE FROM thunder_pauses WHERE h=?",(item['h'],))
                self.next_pause=now+60
                self.pause_retry[item['h']]=now+300
                self.app.note(item,'无法唯一核对迅雷任务，保持下载',level='warn')
            else:return {}
            self.app.wake.set()
            return dict(accepted=True)
        if not self.online():return {}
        if item and item['state']=='request' and item['replacement']!='link-switch' and time.time()-item['stamp']>=15:
            db.execute("DELETE FROM thunder_pauses WHERE h=? AND state='request'",(item['h'],))
            self.pause_retry[item['h']]=now+300
            self.app.note(item,'未能定位迅雷暂停按钮，保留原下载，稍后尝试其他任务',level='warn')
            return {}
        if item and item['replacement']=='link-switch' and item['state'] in ('request','armed') and time.time()-item['stamp']>30:
            db.execute('DELETE FROM thunder_pauses WHERE h=?',(item['h'],))
            self.app.note(item,'换链暂停超时，请核对迅雷窗口及任务状态',level='warn')
            return {}
        if not item:
            if db.execute("SELECT 1 FROM thunder_pauses WHERE state NOT IN ('manual','paused')").fetchone():return {}
            choice=self.pause_choice(now)
            if not choice:return {}
            slow,replacement=choice
            token=secrets.token_hex(16)
            db.execute("""INSERT INTO thunder_pauses(h,nonce,tid,state,stamp,replacement,token)
                VALUES(?,?,?,'request',?,?,?)""",
                (slow['h'],slow['nonce'],slow['tid'],int(time.time()),replacement,token))
            self.app.note(slow,'新任务等待名额，正在核对最慢一路')
            return dict(action='pause',h=slow['h'],tid=slow['tid'],nonce=slow['nonce'],code=slow['code'],token=token)
        if item['state']=='switch':
            if not 0<=time.time()-item['stamp']<15:
                db.execute('DELETE FROM thunder_pauses WHERE h=?',(item['h'],))
                return {}
            db.execute("UPDATE thunder_pauses SET state='request' WHERE h=?",(item['h'],))
            return dict(action='pause',**{k:item[k] for k in ('h','tid','nonce','code','token')})
        if item['state']=='request' and time.time()-item['stamp']<15:
            # The controller did not arm an action. Retry finding the row,
            # never issue a second pause after an invocation was authorized.
            return dict(action='pause',**{k:item[k] for k in ('h','tid','nonce','code','token')})
        if item['state']=='paused':return {}
        # A repeated poll may only verify a lost pause result. Never toggle
        # blindly, even after a service restart.
        return dict(action='resume' if item['state']=='resume' else 'verify',
                    **{k:item[k] for k in ('h','tid','nonce','code','token')})

    def record_pause(self,p):
        # Only an explicit pause observation counts. A stalled byte counter,
        # missing client, or Thunder's own waiting queue never releases a slot.
        db=self.app.db
        h=p['h']
        # Explicitly observed manual resume overrides the parked state.
        parked=db.execute("SELECT * FROM thunder_pauses WHERE h=? AND tid=? AND nonce=?",(h,p['tid'],p['nonce'])).fetchone()
        if parked and p.get('active') is True and parked['state'] in ('paused','resume'):
            if parked['state']=='resume':
                self.control(dict(parked,result='running'),time.monotonic(),observed=True)
            else:
                db.execute("DELETE FROM thunder_pauses WHERE h=?",(h,))
                self.next_pause=time.monotonic()+60
                self.app.wake.set()
            return
        if type(p.get('paused'))!=bool:return
        if p['paused']:
            require(p.get('active') is False and p.get('pct',100)<100)
            if parked and parked['state']=='armed':
                # A verified Agent sample can arrive before the window has
                # repainted its action button. No need to wait for a tooltip.
                self.control(dict(parked,result='paused'),time.monotonic(),observed=True)
                return
            if parked:return
            changed=db.execute("""INSERT OR IGNORE INTO thunder_pauses(h,nonce,tid,state,stamp)
                VALUES(?,?,?,'manual',?)""",(h,p['nonce'],p['tid'],int(time.time()))).rowcount
        elif parked and parked['state']=='manual':
            changed=db.execute("""DELETE FROM thunder_pauses WHERE h=? AND nonce=? AND tid=? AND state='manual'""",
                        (h,p['nonce'],p['tid'])).rowcount
        else:return
        if changed:self.app.wake.set()

    def can_yield(self,h,limit,received):
        # A confirmed move belongs to a previous claim. Never retry an
        # unresolved or declined deletion, or delete without a replacement.
        # A low-speed rotation must never erase an existing download.  The
        # persisted high-water counter also protects against a reset or stale
        # zero from the client; only an explicit integer zero qualifies.
        if type(received)!=int or received!=0 or self.env.get('SLOW_REQUEUE')!='yes' or self.slot_count()!=limit:return False
        db=self.app.db
        if db.execute("SELECT 1 FROM thunder_yields WHERE (state='issued' AND confirmed=0) OR (h=? AND state NOT IN ('moved','protected')) LIMIT 1",(h,)).fetchone():return False
        candidate=db.execute("""SELECT b.estimate FROM tasks t JOIN thunder_jobs j USING(h)
            JOIN thunder_source s USING(h) JOIN thunder_space b USING(h)
            LEFT JOIN thunder_yields y USING(h)
            WHERE t.phase='queued' AND t.error='' AND j.tid='' AND j.ready=0 AND j.files=''
            AND j.detail NOT LIKE '错误%' AND b.finished=0 AND b.received=0 AND s.ack=0 AND s.authorized=0
            AND (y.h IS NULL OR (y.state='moved' AND y.confirmed=0))
            ORDER BY y.h IS NOT NULL,coalesce(y.id,t.rowid) LIMIT 1""").fetchone()
        if not candidate or not candidate[0]:return False
        active=db.execute("""SELECT j.h,b.received,b.estimate
            FROM tasks t JOIN thunder_jobs j USING(h)
            JOIN thunder_space b USING(h) JOIN thunder_source s USING(h)
            WHERE t.phase='waiting' AND t.error='' AND j.tid!='' AND j.ready=0 AND j.files=''
            AND NOT EXISTS(SELECT 1 FROM thunder_pauses p WHERE p.h=j.h)
            AND j.pct<100 AND j.detail='迅雷下载中' AND b.finished=0 AND s.ack=0 AND s.authorized=0
            AND NOT EXISTS(SELECT 1 FROM thunder_yields y WHERE y.h=t.h AND y.confirmed=1)""").fetchall()
        if len(active)!=limit or not any(x['h']==h and x['received']==0 for x in active):return False
        if self.share and not self.native_allocation:
            # Do not count bytes that might be released by the pending deletion.
            try:budget=self.local_free()-int(self.env.get('SSD_RESERVE_GIB','20'))*2**30
            except (ValueError,OSError,RuntimeError):return False
            # A manual pause frees a slot, not its pending allocation. Charge
            # the same set of claims as admission, including outstanding offers.
            for x in self.reservation_rows():
                if x['h']==h or x['detail'].startswith('错误'):continue
                if x['tid']:budget-=self.outstanding(x['h'],x['size'],x['received'])
                elif x['offered']:budget-=self.hold_size(x['size'])
            if self.hold_size(candidate[0])>budget:return False
        return not db.execute(
            'SELECT 1 FROM thunder_parts WHERE h=? UNION ALL SELECT 1 FROM thunder_local WHERE h=?',(h,h)).fetchone()

    def authorize_yield(self,p,now):
        h=p['h']
        old=self.samples.get(h)
        policy=self.slow_policy()
        n=p.get('received')
        # The second direct detail request is also evidence, even when it
        # fails the permit conditions. Persist its high-water before refusal
        # so a later stale zero cannot silently lose this protection.
        if type(n)==int and 0<n<2**50 and p.get('protocol')=='requeue-v2':
            self.app.db.execute('''UPDATE thunder_space SET received=MAX(received,?)
                WHERE h=? AND EXISTS(SELECT 1 FROM thunder_jobs WHERE h=? AND nonce=? AND tid=? AND tid!='')''',
                (n,h,h,p['nonce'],p['tid']))
        if (p.get('protocol')!='requeue-v2' or not policy or not old or old['identity']!=(p['nonce'],p['tid'],policy)
                or old['rate'] is None or not 0<=now-old['at']<=5 or not old['total']
                or type(n)!=int or n!=0 or old['last']!=0 or old['base']!=0
                or n>=old['total'] or p.get('total',old['total'])!=old['total']):return {}
        # The final detail read can cross the progress floor after the
        # previous speed sample. Re-evaluate before granting deletion.
        old.update(last=n,seen=now)
        self.guard_progress(old,now,policy)
        if (old['guarding'] or now-old['start']<self.slow_wait(policy,n,old['total'],old['moves'])
                or not self.can_yield(h,policy[2],n)):return {}
        token=secrets.token_hex(16)
        # Allocate a new queue position even if no new tasks arrived.
        changed=self.app.db.execute("""INSERT INTO thunder_yields(h,nonce,tid,permit,state,stamp,permit_received)
            VALUES(?,?,?,?,'issued',?,?)
            ON CONFLICT(h) DO UPDATE SET id=excluded.id,nonce=excluded.nonce,
              tid=excluded.tid,permit=excluded.permit,state='issued',stamp=excluded.stamp,tail=NULL,
              permit_received=excluded.permit_received
            WHERE confirmed=0 AND ((state='moved' AND nonce IS NOT excluded.nonce) OR state='protected')""",
            (h,p['nonce'],p['tid'],token,int(time.time()),n)).rowcount
        if not changed:return {}
        self.samples.pop(h,None)
        # Even one byte crossing between approval and the Agent's final
        # authoritative detail read invalidates the permission. Older Agents
        # already honor maxReceived, so deploying this side is protective.
        return dict(permit=token,limit=policy[1],maxReceived=0)

    def slow_progress(self,p,now):
        h=p['h']
        policy=self.slow_policy()
        n=p.get('received')
        total=p.get('total')
        if (p.get('active') is not True or type(n)!=int or not 0<=n<2**50
                or p['pct']>=100 or total is not None and (type(total)!=int or not n<total<2**50)):
            self.samples.pop(h,None)
            return {}
        old=self.samples.get(h)
        # Monotonic, roughly ten-second windows also cover a stalled counter.
        # Missing heartbeats, counter resets and configuration changes break continuity.
        identity=(p['nonce'],p['tid'],policy)
        if not old or old['identity']!=identity or old['total']!=total or not 0<=now-old['seen']<=25 or n<old['last']:
            moved=self.app.db.execute('SELECT moves,state FROM thunder_yields WHERE h=?',(h,)).fetchone()
            self.samples[h]=dict(identity=identity,total=total,seen=now,last=n,at=now,start=now,base=n,rate=None,rank_bytes=n,
                                 eligible=bool(moved and moved[0]>=2 and moved[1] in ('moved','protected')),
                                 moves=moved[0] if moved else 0,watch_at=now,watch_bytes=n,advancing=None,guarding=False,
                                 fast_windows=0)
            return {}
        # Freeze completion ratios together before this round's first
        # update. Otherwise near-equal jobs can all look like the leader
        # in turn and keep resetting one another's slow timers forever.
        if policy[3] and now>=self.next_rank:
            self.next_rank=now+60
            for s in self.samples.values():s['rank_bytes']=s['last']
        old.update(seen=now,last=n)
        elapsed=now-old['at']
        if elapsed<10:return {}
        rate=(n-old['base'])/elapsed
        old.update(at=now,base=n,rate=rate)
        self.guard_progress(old,now,policy)
        if rate>=policy[1]:old['start']=now
        if (p.get('protocol')=='requeue-v2' and total and not old['guarding']
                and now-old['start']>=self.slow_wait(policy,n,total,old['moves'])
                and self.can_yield(h,policy[2],n)):
            return dict(checkSlow='requeue-v2')
        return {}

    def creation_clear(self,h):
        if self.cleared_folder(h):return True
        retired=self.app.db.execute('SELECT reason FROM thunder_retired_claims WHERE h=? ORDER BY rowid DESC LIMIT 1',(h,)).fetchone()
        if not retired:return False
        if retired[0]=='resubmit-ed2k':return self.empty_ed2k_control(h)
        return retired[0]=='requeue-magnet' and self.magnet_metadata_only(h)

    def empty_ed2k_control(self,h):
        # Thunder sometimes leaves one empty ED2K control file. Never remove it.
        try:
            require(re.fullmatch(r'[0-9a-f]{40}',h))
            folder=self.local_root()/h
            if folder.resolve()!=folder:return False
            cfg,=folder.iterdir()
            st=cfg.lstat()
            return cfg.name.endswith('.xlemule.cfg') and stat.S_ISREG(st.st_mode) and st.st_size==0
        except (OSError,ValueError,RuntimeError):return False

    def create_once(self,h,row):
        db=self.app.db
        nonce=row['nonce']
        require(self.share and not row['tid'] and not row['files'] and
                db.execute('SELECT 1 FROM thunder_offers WHERE h=? AND nonce=?',(h,nonce)).fetchone())
        old=db.execute('SELECT nonce,stamp FROM thunder_creations WHERE h=?',(h,)).fetchone()
        if old and old[0]==nonce:
            if time.time()-old[1]>60:self.expire_creation(row)
            return {}
        if not self.creation_clear(h):
            return dict(residue=True)
        db.execute("INSERT OR REPLACE INTO thunder_creations VALUES(?,?,?)",(h,nonce,int(time.time())))
        return dict(allowed=True)

    def expire_creation(self,row):
        # A lost permit response and an interrupted SDK call look identical.
        # Free the queue slot, but never release the permit on a timeout.
        self.dispatch(dict(op='error',h=row['h'],nonce=row['nonce'],reason='pending'),None)

    def late_creation(self,row,p):
        # Only a reply for the same unresolved claim may clear this specific
        # error. A cancellation, another failure, or any other ID wins.
        db=self.app.db
        h,nonce=row['h'],row['nonce']
        tid=str(p.get('tid',''))
        progress=p['op']=='progress'
        require(self.share and not row['tid'] and not row['files'] and
                db.execute("SELECT 1 FROM thunder_creations JOIN thunder_offers USING(h,nonce) WHERE h=? AND nonce=?",
                           (h,nonce)).fetchone())
        if progress:
            require(re.fullmatch(r'[0-9]{1,24}',tid) and type(p.get('pct'))==int and 0<=p['pct']<=100)
            require(not db.execute("""SELECT 1 FROM thunder_jobs WHERE tid=?
                UNION ALL SELECT 1 FROM thunder_retired_claims WHERE tid=?
                UNION ALL SELECT 1 FROM thunder_yields WHERE tid=?""",(tid,tid,tid)).fetchone())
        else:
            require(p['op']=='error' and p.get('reason')=='storage' and not tid)
        db.execute('SAVEPOINT reconcile_creation')
        try:
            require(db.execute("UPDATE tasks SET error='' WHERE h=? AND phase='waiting' AND error=?",
                               (h,CREATE_PENDING)).rowcount==1)
            db.execute("UPDATE thunder_jobs SET tid=?,detail='' WHERE h=?",(tid,h))
        except BaseException:
            db.execute('ROLLBACK TO reconcile_creation')
            raise
        finally:db.execute('RELEASE reconcile_creation')

    def cleared_folder(self,h):
        # Only look at directory entries. An unavailable share, unexpected file
        # or symlink must never be interpreted as permission to reuse the path.
        def fail(exc):raise exc
        try:
            require(re.fullmatch(r'[0-9a-f]{40}',h))
            root=self.local_root()/h
            try:root.lstat()
            except FileNotFoundError:return True
            if root.is_symlink() or not root.is_dir() or root.resolve()!=root:return False
            for folder,dirs,files in os.walk(root,onerror=fail):
                if files or any((Path(folder)/d).is_symlink() for d in dirs):return False
            return True
        except (OSError,ValueError,RuntimeError):return False

    def yield_receipt(self,p):
        db=self.app.db
        h=p['h']
        item=db.execute('SELECT * FROM thunder_yields WHERE h=? AND tid=? AND nonce=? AND permit=?',
                        (h,p['tid'],p['nonce'],p['permit'])).fetchone()
        require(item and type(p.get('deleted'))==bool)
        if item['state']!='issued':
            require((item['state']=='moved')==p['deleted'])
            return dict(accepted=True)
        require(not item['confirmed'] or p['deleted'])
        if not p['deleted'] and p.get('protectedProgress') is True:
            # A successful final detail read can uncover positive bytes after
            # a zero-byte permit. Persist verified receipt evidence even if a
            # later report or process restart would otherwise show zero.
            received=p.get('protectedReceived')
            if type(received)==int and 0<received<2**50:
                db.execute('''UPDATE thunder_space SET received=MAX(received,?)
                    WHERE h=? AND EXISTS(SELECT 1 FROM thunder_jobs WHERE h=? AND nonce=? AND tid=?)''',
                    (received,h,h,p['nonce'],p['tid']))
            # The Agent crossed the boundary before invoking delete. A later
            # permit is safe only after another continuous low-speed interval.
            db.execute("UPDATE thunder_yields SET state='protected' WHERE h=? AND state='issued'",(h,))
            return dict(accepted=True)
        if p['deleted'] and (self.share or item['confirmed']) and not self.cleared_folder(h):
            # The agent has already removed the task. Persist the receipt so it
            # can forget the claim, then recheck locally without a second delete.
            self.recheck_at[h]=time.monotonic()+30
            if not item['confirmed']:
                db.execute("UPDATE thunder_yields SET confirmed=1 WHERE h=? AND state='issued'",(h,))
                msg='迅雷任务已删除，目录有残留或暂时无法核对，保留文件并自动复查'
                db.execute("UPDATE thunder_jobs SET detail=? WHERE h=?",(msg,h))
                task=db.execute('SELECT * FROM tasks WHERE h=?',(h,)).fetchone()
                if hasattr(self.app,'note') and task:self.app.note(task,msg,level='warn')
                self.holds.discard(h)
                self.local_dirty=True
                self.app.wake.set()
            return dict(accepted=True)
        # Keep the legacy tail for rollback. New scheduling uses the permit id.
        # The trigger changes claim, progress and scheduler phase atomically.
        db.execute("""UPDATE thunder_yields SET state=?,confirmed=0,moves=moves+?,tail=(SELECT max(rowid) FROM tasks)
            WHERE h=? AND state='issued'""",('moved' if p['deleted'] else 'kept',int(p['deleted']),h))
        self.recheck_at.pop(h,None)
        if p['deleted']:
            self.holds.discard(h)
            self.local_dirty=True
        task=db.execute('SELECT * FROM tasks WHERE h=?',(h,)).fetchone()
        if hasattr(self.app,'note') and 'code' in task.keys():
            msg='低速让位未确认删除，保留任务，不再自动删除'
            if p['deleted']:
                n=item['permit_received']
                reported=f'清理前最后上报 {n} 字节' if n is not None else '清理前无字节记录'
                msg=(f"持续低速，迅雷已清理临时文件，第 {item['moves']+1} 次让位，{reported}，"
                     "保留链接和资料移至队尾，重新下载后重新计时")
            self.app.note(task,msg,level='warn')
        self.app.wake.set()
        return dict(accepted=True)

    @staticmethod
    def remember_retired(db,h,reason):
        require(reason in ('resubmit-ed2k','requeue-magnet','replace-link','delete-bridge-record'))
        row=db.execute("""SELECT j.nonce,j.tid,CASE WHEN coalesce(s.uri,'')!='' THEN 1 ELSE 0 END,b.received
            FROM thunder_jobs j JOIN thunder_source s USING(h) LEFT JOIN thunder_space b USING(h)
            WHERE j.h=? AND j.tid!=''""",(h,)).fetchone()
        require(row and re.fullmatch('[0-9a-f]{40}',h) and
                re.fullmatch('[0-9a-f]{32}',row[0]) and re.fullmatch('[0-9]{1,24}',row[1]))
        db.execute("""INSERT OR IGNORE INTO thunder_retired_claims
            (h,nonce,tid,ed2k,received,reason,stamp) VALUES(?,?,?,?,?,?,?)""",
                   (h,*row,reason,int(time.time())))

    @staticmethod
    def failure_claims(db):
        return db.execute("""SELECT j.h,j.nonce,j.tid,CASE WHEN coalesce(s.uri,'')!='' THEN 1 ELSE 0 END AS ed2k,
            CASE WHEN t.phase IN ('done','cancelled','skipped') THEN 'terminal-error' ELSE 'active-error' END AS scope
            FROM thunder_jobs j JOIN tasks t USING(h) LEFT JOIN thunder_source s USING(h)
            WHERE t.error!='' AND j.tid!=''
            UNION ALL SELECT j.h,j.nonce,j.tid,CASE WHEN coalesce(s.uri,'')!='' THEN 1 ELSE 0 END,'active'
            FROM thunder_jobs j JOIN tasks t USING(h) LEFT JOIN thunder_source s USING(h)
            WHERE t.phase='waiting' AND t.error='' AND j.tid!='' AND j.files='' AND j.ready=0
            UNION ALL SELECT h,nonce,tid,ed2k,'retired' FROM thunder_retired_claims""").fetchall()

    @staticmethod
    def failure_summary(db):
        counts={};tracked={};stale={};cut=int(time.time())-900
        claims={(r[0],r[1],r[2]):r[4] for r in Thunder.failure_claims(db)}
        for scope in claims.values():tracked[scope]=tracked.get(scope,0)+1
        for h,nonce,tid,old_scope,status,stamp in db.execute("SELECT h,nonce,tid,scope,status,observed FROM thunder_failure_observations"):
            scope=claims.get((h,nonce,tid))
            if scope is None:
                if old_scope!='unmatched-local-claim':continue
                scope=old_scope
            if stamp<cut:stale[scope]=stale.get(scope,0)+1
            if status in ('error','running','wait','ready','pause','done','missing','unknown','unverified'):
                group=counts.setdefault(scope,{})
                group[status]=group.get(status,0)+1
        return dict(tracked=tracked,observed=counts,stale=stale,staleAfterSeconds=900,scope='bridge-owned-claims-only',readOnly=True,latest=db.execute('SELECT coalesce(max(observed),0) FROM thunder_failure_observations').fetchone()[0])

    @staticmethod
    def queue_delete(db,h,nonce,tid,code,ed2k,*,historical=False):
        require(re.fullmatch('[0-9a-f]{40}',h) and re.fullmatch('[0-9a-f]{32}',nonce) and re.fullmatch('[0-9]{1,24}',tid))
        db.execute("""INSERT INTO thunder_deletions(h,nonce,tid,code,ed2k,historical,token,state,stamp)
            VALUES(?,?,?,?,?,?,?,'pending',?)""",(h,nonce,tid,code,int(ed2k),int(historical),secrets.token_hex(16),int(time.time())))

    def deletion(self,p):
        db=self.app.db
        variant=db.execute('SELECT * FROM thunder_variants WHERE h=? AND nonce=? AND tid=? AND token=?',
            (p.get('h'),p.get('nonce'),p.get('tid'),p.get('token'))).fetchone()
        if variant:return self.variant_cleanup(p,variant)
        r=db.execute("SELECT * FROM thunder_deletions WHERE token=? AND h=? AND tid=? AND nonce=?",
            (p.get('token'),p.get('h'),p.get('tid'),p.get('nonce'))).fetchone()
        require(r)
        if p['op']=='deleteCheck':
            if r['state']!='pending':return {}
            if r['historical']==3:
                # Explicit admin deletion is scoped to this exact cancelled claim.
                if p.get('switchDelete') is not True or not db.execute("""SELECT 1 FROM thunder_jobs j
                    JOIN tasks t USING(h) JOIN thunder_source s USING(h)
                    WHERE j.h=? AND j.nonce=? AND j.tid=? AND t.code=? AND t.phase='cancelled'
                    AND s.ack!=1 AND NOT EXISTS(SELECT 1 FROM thunder_yields WHERE h=t.h AND state='issued')""",
                    (r['h'],r['nonce'],r['tid'],r['code'])).fetchone():return {}
            if r['historical']==2:
                # A switch only authorizes the exact retired download.
                if p.get('switchDelete') is not True:return {}
                if not db.execute("""SELECT 1 FROM thunder_jobs j JOIN tasks t USING(h)
                    JOIN thunder_link_history l ON l.h=t.h AND l.code=t.code
                    JOIN thunder_space b ON b.h=t.h JOIN thunder_source s ON s.h=t.h
                    WHERE j.h=? AND j.nonce=? AND j.tid=? AND t.phase='cancelled'
                    AND j.files='' AND j.ready=0 AND b.finished=0 AND s.authorized=0 AND s.ack=0
                    AND NOT EXISTS(SELECT 1 FROM thunder_parts WHERE h=t.h)
                    AND NOT EXISTS(SELECT 1 FROM thunder_local WHERE h=t.h)""",
                    (r['h'],r['nonce'],r['tid'])).fetchone():return {}
            conflict=db.execute("""SELECT 1 FROM thunder_jobs j JOIN tasks t USING(h)
                WHERE (j.h=? OR j.tid=?) AND (t.phase!='cancelled' OR j.h!=? OR ?=0)""",
                (r['h'],r['tid'],r['h'],r['historical'])).fetchone()
            if conflict:return {}
            if self.share:
                folder=self.local_root()/r['h']
                if folder.is_symlink() or folder.resolve()!=folder:return {}
                if r['historical']==1 and not self.cleared_folder(r['h']):return {}
                if folder.exists():
                    def fail(exc):raise exc
                    for root,dirs,files in os.walk(folder,onerror=fail):
                        if any((Path(root)/k).is_symlink() for k in dirs+files):return {}
            return dict(allowed=True,wholeTask=True) if r['historical']==3 else dict(allowed=True)
        if r['state']!='pending':return dict(accepted=True)
        result=p.get('result')
        require(result in ('deleted','missing','active','identity','claim','files','refused','blocked'))
        if result in ('deleted','missing'):
            if self.share and not self.cleared_folder(r['h']):result='residue'
            db.execute("""UPDATE thunder_failure_observations SET status='missing',received=NULL,observed=?
                WHERE h=? AND nonce=? AND tid=?""",(int(time.time()),r['h'],r['nonce'],r['tid']))
        db.execute("UPDATE thunder_deletions SET state=?,stamp=? WHERE token=?",(result,int(time.time()),r['token']))
        if r['historical']==3:self.app.wake.set()
        return dict(accepted=True)

    def failure_audit_plan(self):
        db=self.app.db;cut=int(time.time())-120;out=[]
        claims=self.failure_claims(db)
        known={tuple(r[:3]) for r in claims}
        for h,nonce,tid in db.execute("""SELECT f.h,f.nonce,f.tid FROM thunder_failure_observations f
                WHERE f.scope='unmatched-local-claim' AND f.status!='missing'
                AND NOT EXISTS(SELECT 1 FROM thunder_jobs j WHERE j.h=f.h AND j.nonce=f.nonce AND j.tid=f.tid)"""):
            if (h,nonce,tid) not in known:claims.append((h,nonce,tid,0,'unmatched-local-claim'))
        for row in claims:
            h,nonce,tid,ed2k,scope=row
            if not (re.fullmatch('[0-9a-f]{40}',h) and re.fullmatch('[0-9a-f]{32}',nonce) and re.fullmatch('[0-9]{1,24}',tid)):continue
            previous=db.execute('SELECT observed FROM thunder_failure_observations WHERE h=? AND nonce=? AND tid=? AND scope=?',(h,nonce,tid,scope)).fetchone()
            if previous and previous[0]>cut:continue
            out.append((previous[0] if previous else 0,dict(h=h,nonce=nonce,tid=tid,ed2k=bool(ed2k),scope=scope)))
        out.sort(key=lambda item:item[0])
        return dict(claims=[claim for _,claim in out[:6]])

    def failure_audit_report(self,p,discover=False):
        db=self.app.db;h,nonce,tid=p.get('h'),p.get('nonce'),p.get('tid')
        require(isinstance(h,str) and re.fullmatch('[0-9a-f]{40}',h) and isinstance(nonce,str) and re.fullmatch('[0-9a-f]{32}',nonce) and
                isinstance(tid,str) and re.fullmatch('[0-9]{1,24}',tid))
        status=p.get('status');received=p.get('received')
        require(status in ('error','running','wait','ready','pause','done','missing','unknown','unverified'))
        require(received is None or type(received)==int and 0<=received<2**50)
        require(status not in ('unknown','unverified','missing') or received is None)
        row=next((r for r in self.failure_claims(db) if (r[0],r[1],r[2])==(h,nonce,tid)),None)
        if row:scope=row[4]
        else:
            if not discover:
                known=db.execute("SELECT 1 FROM thunder_failure_observations WHERE h=? AND nonce=? AND tid=? AND scope='unmatched-local-claim'",(h,nonce,tid)).fetchone()
                if not known:return dict(accepted=False)
            elif status!='error':return dict(accepted=False)
            # Never classify an ordinary current claim as unmatched. A stale
            # audit reply is not allowed to change the active task.
            if db.execute('SELECT 1 FROM thunder_jobs WHERE h=? AND nonce=? AND tid=?',(h,nonce,tid)).fetchone():return dict(accepted=False)
            scope='unmatched-local-claim'
            exists=db.execute('SELECT 1 FROM thunder_failure_observations WHERE h=? AND nonce=? AND tid=?',(h,nonce,tid)).fetchone()
            require(exists or db.execute("SELECT count(*) FROM thunder_failure_observations WHERE scope='unmatched-local-claim'").fetchone()[0]<512)
        db.execute("""INSERT OR REPLACE INTO thunder_failure_observations (h,nonce,tid,scope,status,received,observed)
            VALUES(?,?,?,?,?,?,?)""",(h,nonce,tid,scope,status,received,int(time.time())))
        return dict(accepted=True)

    @staticmethod
    def empty_downloads(db):
        # A displayed 0% is not proof of zero bytes. Only an explicit final
        # failure and matching historical counters qualify for link management.
        return dict(db.execute("""SELECT t.h,j.tid FROM tasks t JOIN thunder_jobs j USING(h)
            JOIN thunder_source s USING(h) JOIN thunder_space b USING(h)
            WHERE t.phase='waiting' AND t.error=j.detail AND j.detail IN (?,?)
            AND j.tid!='' AND j.pct=0 AND j.files='' AND j.ready=0
            AND b.received=0 AND b.finished=0 AND s.ack=0 AND s.authorized=0
            AND NOT EXISTS(SELECT 1 FROM thunder_parts WHERE h=t.h)
            AND NOT EXISTS(SELECT 1 FROM thunder_local WHERE h=t.h)
            AND NOT EXISTS(SELECT 1 FROM thunder_yields WHERE h=t.h AND state='issued')""",
            (EMPTY_ED2K,EMPTY_MAGNET)))

    @staticmethod
    def failed_ed2k(db,h):
        # Only an unstarted, failed ED2K claim can be detached. Never discard files.
        return db.execute("""SELECT j.tid FROM thunder_jobs j JOIN tasks t USING(h)
            JOIN thunder_source s USING(h) JOIN thunder_space d USING(h)
            WHERE j.h=? AND t.phase='waiting' AND t.error=j.detail
            AND j.detail=? AND s.uri LIKE 'ed2k://%'
            AND j.tid!='' AND j.files='' AND j.ready=0 AND j.pct=0
            AND d.received=0 AND d.finished=0 AND s.authorized=0 AND s.ack=0
            AND NOT EXISTS (SELECT 1 FROM thunder_parts WHERE h=j.h)""",(h,EMPTY_ED2K)).fetchone()

    def retry_empty(self,h,tid):
        # A claim is single use. Keep its history so the Agent can still
        # veto a duplicate if the previous download resumed in the meantime.
        db=self.app.db
        with self.lock:
            if not tid or self.empty_downloads(db).get(h)!=tid:return 0
            if db.execute("""SELECT 1 FROM thunder_jobs j JOIN thunder_failure_observations f
                    USING(h,nonce,tid) WHERE j.h=? AND (f.received>0 OR f.status NOT IN ('missing','error'))""",(h,)).fetchone():return 0
            ed=self.failed_ed2k(db,h)
            if not ed and not db.execute("SELECT 1 FROM thunder_source WHERE h=? AND coalesce(uri,'')=''",(h,)).fetchone():return 0
            if self.share and not self.cleared_folder(h):
                if not (self.empty_ed2k_control(h) if ed else self.magnet_metadata_only(h)):return 0
            return self._renew_empty(h,'resubmit-ed2k' if ed else 'requeue-magnet')

    def resubmit_ed2k(self,h,tid):
        with self.lock:
            row=self.failed_ed2k(self.app.db,h)
            if not row or row[0]!=tid:return 0
            return self._renew_empty(h,'resubmit-ed2k')

    def _renew_empty(self,h,reason):
        db=self.app.db
        if db.execute("SELECT 1 FROM thunder_deletions WHERE h=? AND state='pending'",(h,)).fetchone():return 0
        db.execute('SAVEPOINT new_empty_claim')
        try:
            self.remember_retired(db,h,reason)
            require(db.execute("UPDATE thunder_jobs SET nonce=?,tid='',detail='' WHERE h=?",
                               (secrets.token_hex(16),h)).rowcount==1)
            require(db.execute("UPDATE tasks SET phase='queued',error='' WHERE h=? AND phase='waiting' AND error!=''",(h,)).rowcount==1)
        except BaseException:
            db.execute('ROLLBACK TO new_empty_claim')
            raise
        finally:db.execute('RELEASE new_empty_claim')
        self.holds.discard(h)
        self.local_dirty=True
        self.app.wake.set()
        return 1

    def direct(self,h):
        return self.app.db.execute('SELECT parent,dev,ino FROM thunder_targets WHERE h=?',(h,)).fetchone()

    def prepare(self,h,parent):
        require(re.fullmatch('[0-9a-f]{40}',h) and parent.is_absolute() and parent.resolve()==parent)
        st=parent.stat()
        require(parent.is_dir() and not self.row(h)['files'])
        path=parent/('.bridge-recv-'+h)
        require(not path.exists() and not path.is_symlink())
        self.app.db.execute('INSERT INTO thunder_targets VALUES(?,?,?,?)',
                            (h,str(parent),str(st.st_dev),str(st.st_ino)))

    def online(self):
        return self.last is not None and time.monotonic()-self.last<30

    def row(self,h):
        return self.app.db.execute('SELECT * FROM thunder_jobs WHERE h=?',(h,)).fetchone()

    def switch_agent_online(self):
        return self.switch_agent is not None and time.monotonic()-self.switch_agent<30

    def assign(self,h,ed=None,estimate=0,*,db=None):
        if db is None:db=self.app.db
        # Called only for freshly enqueued magnets, never during retries or recovery.
        require(bool(self.key))
        if ed:estimate=int(ed.split('|')[3])
        if estimate: db.execute('INSERT OR REPLACE INTO thunder_sizes VALUES(?,?,?)',(h,estimate,'exact' if ed else 'page'))
        db.execute('INSERT OR IGNORE INTO thunder_space(h,estimate) VALUES(?,?)',
                            (h,estimate or 8*2**30))
        db.execute('INSERT OR IGNORE INTO thunder_source(h,uri) VALUES(?,?)',(h,ed))
        db.execute('INSERT OR IGNORE INTO thunder_jobs(h,nonce) VALUES(?,?)',(h,secrets.token_hex(16)))

    def folder(self,h):
        require(re.fullmatch('[0-9a-f]{40}',h))
        route=self.direct(h)
        if route:
            parent=Path(route[0])
            st=parent.stat()
            require((str(st.st_dev),str(st.st_ino))==tuple(route)[1:])
            root=parent/('.bridge-recv-'+h)
        else:root=self.app.ssd/'thunder'/h
        require(root.resolve()==root)
        return root

    @staticmethod
    def stat_signature(st):
        require(stat.S_ISREG(st.st_mode) and st.st_nlink==1)
        return f'{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}'

    @staticmethod
    def signature(path):
        return Thunder.stat_signature(path.lstat())

    def verify_part(self,h,path,index):
        record=self.app.db.execute('SELECT sig FROM thunder_parts WHERE h=? AND idx=?',(h,index)).fetchone()
        try:
            sig=self.signature(path) if path.exists() or path.is_symlink() else None
            require((record[0] if record else None)==sig)
            return sig
        except (OSError,ValueError):
            self.app.db.execute("UPDATE thunder_jobs SET detail='错误：接收盘断点文件发生变化，保留迅雷副本' WHERE h=? AND ready=0",(h,))
            raise ValueError('changed partial file') from None

    def transfer_active(self):
        return self.app.db.execute("""SELECT 1 FROM thunder_jobs j JOIN tasks t USING(h)
            WHERE j.ready=0 AND j.files!='' AND t.phase='waiting' AND t.error=''
            AND j.detail NOT LIKE '错误%' LIMIT 1""").fetchone() is not None

    @contextmanager
    def library_write(self):
        # Plan dispatch and admission must share the lock. Never start a long
        # merge or publication between two batches of the same transfer.
        with self.lock:
            if self.transfer_active() or not self.writer.acquire(False):raise WriterBusy()
        try:yield
        finally:self.writer.release()

    def commit_merge(self,h,folder,dest,entries,pending):
        # Persist verified inputs and output identity BEFORE rename. A restart
        # on either side of rename can finish without remuxing the video.
        temp,raw,sig,duration=pending
        require(re.fullmatch(r'\.joining-[a-f0-9]{24}',temp) and json.loads(raw)==entries)
        stage=folder/temp
        if os.path.lexists(stage):
            require(not os.path.lexists(dest) and self.signature(stage)==sig)
            exchange(stage,dest,1)
        require(self.signature(dest)==sig)
        if hasattr(os,"O_DIRECTORY"):
            fd=os.open(folder,os.O_DIRECTORY)
            try:os.fsync(fd)
            finally:os.close(fd)
        db=self.app.db
        db.execute("INSERT OR IGNORE INTO thunder_merges VALUES(?,?,?,?)",(h,raw,sig,duration))
        saved=db.execute("SELECT inputs,sig,duration FROM thunder_merges WHERE h=?",(h,)).fetchone()
        require(tuple(saved)==(raw,sig,duration))
        db.execute("DELETE FROM thunder_merge_pending WHERE h=?",(h,))
        return duration

    def separate_mp4(self,t,paths,entries,stop,*,probes=None):
        if t['mode']!='new' or self.app.replacement(t['h']):
            raise stop('分段影片不允许自动覆盖已有版本')
        stem=t['code']+('-LTX' if t['src']=='LTX' else '')
        # Cleanup already has a publication receipt. Check it against the
        # pinned sources instead of probing every stream again on each poll.
        if t['phase']=='cleanup':
            record=self.app.db.execute('SELECT files FROM qb_manifest WHERE h=?',(t['h'],)).fetchone()
            if not record:raise stop('缺少分段凭据')
            bundle=json.loads(record[0])
            mapping=bundle.get('segments',{})
            require(bundle['entries']==entries and bundle['video']==str(paths[0]) and len(mapping)==len(paths))
            for i,path in enumerate(paths,1):
                name=stem+('' if i==1 else ' - Segment %02d'%i)+'.mp4'
                require(mapping[name][0]==path.name)
            self.app.download_bundle=bundle
            return paths[0]
        segments={}
        for i,path in enumerate(paths,1):
            info=_mp4_probe(path) if probes is None else probes[path]
            tracks=info['streams']
            videos=[v for v in tracks if v['codec_type']=='video']
            if (len(videos)!=1 or not any(v['codec_type']=='audio' for v in tracks)
                or videos[0]['codec_name'] not in ('h264','hevc') or min(videos[0]['width'],videos[0]['height'])<=0):
                raise stop('第 %d 段音视频轨道不完整，保留原件'%i)
            seconds=float(info['format']['duration'])
            require(0<seconds<86400 and abs(float(videos[0]['duration'])-seconds)<1)
            # Some MP4 tracks omit duration entirely. Reject known truncated
            # audio without treating an absent optional field as zero.
            audio=[float(s['duration']) for s in tracks if s['codec_type']=='audio'
                   and s.get('duration') not in (None,'N/A')]
            if audio and not any(n>0 and abs(n-seconds)<1 for n in audio):
                raise stop('第 %d 段音频时长异常，保留原件'%i)
            name=stem+('' if i==1 else ' - Segment %02d'%i)+'.mp4'
            segments[name]=[path.name,seconds]
        raw=json.dumps(entries,sort_keys=True)
        db=self.app.db
        db.execute('INSERT OR IGNORE INTO thunder_separate VALUES(?,?)',(t['h'],raw))
        require(db.execute('SELECT inputs FROM thunder_separate WHERE h=?',(t['h'],)).fetchone()[0]==raw)
        self.app.download_bundle=dict(h=t['h'],video=str(paths[0]),entries=entries,
            subs={},extras=False,segments=segments)
        return paths[0]

    def assembled(self,t,folder,files,stop):
        import subprocess
        h=t['h']
        db=self.app.db
        base=series(files)
        if not base or not self.direct(h):raise stop('分卷编号或接收目录异常，保留全部文件')
        # Run the regular conflict check against the common stem before doing any I/O.
        if not self.app.check_title(t,Path(base+'.mp4')):raise stop('分卷番号不明确，保留原件')
        paths=[folder/f['name'] for f in files]
        wmv=paths[0].suffix.lower()=='.wmv'
        dest=folder/(t['code']+('.mkv' if wmv else '.mp4'))
        def inputs():
            result={}
            for i,path in enumerate(paths):
                sig=self.verify_part(h,path,i)
                require(sig and path.stat().st_size==files[i]['size'])
                result[path.name]=self.app.identity(path)
            return result
        saved=db.execute('SELECT inputs,sig,duration FROM thunder_merges WHERE h=?',(h,)).fetchone()
        try:
            entries=inputs()
            pending=db.execute('SELECT temp,inputs,sig,duration FROM thunder_merge_pending WHERE h=?',(h,)).fetchone()
            if not pending and not saved and not wmv:
                if set(os.listdir(folder))!=set(entries):raise stop('分卷目录有未登记文件，保留原件')
                # Avoid another full write after a previous mux failed validation.
                if (db.execute('SELECT 1 FROM thunder_separate WHERE h=?',(h,)).fetchone() or
                    db.execute("SELECT 1 FROM events WHERE h=? AND level='error' AND detail=? LIMIT 1",
                               (h,'分卷文件身份、帧数或时长校验失败，保留原件')).fetchone()):
                    return self.separate_mp4(t,paths,entries,stop)
                # Reuse only this attempt's input probes. Recheck source identities
                # before consuming them and always probe the merged output afresh.
                probes={path:_mp4_probe(path) for path in paths}
                require(entries==inputs())
                try:
                    configs=[_mp4_config(_merge_tracks(probes[path])) for path in paths]
                    split=any(c!=configs[0] for c in configs[1:])
                except (ValueError,KeyError):
                    split=True
                if split:
                    return self.separate_mp4(t,paths,entries,stop,probes=probes)
            if pending:
                with self.library_write():
                    duration=self.commit_merge(h,folder,dest,entries,pending)
                self.app.note(t,'恢复已校验的合并结果，未重新读取分卷')
            elif saved:
                require(json.loads(saved[0])==entries and self.signature(dest)==saved[1])
            else:
                if t['phase'] not in ('waiting','deferred'):raise stop('合并记录缺失，禁止清理')
                if os.path.lexists(dest) or set(os.listdir(folder))!=set(entries):
                    raise stop('分卷目录有未登记文件，保留文件待核对')
                reserve=int(self.env.get('RESERVE_GIB','10'))*2**30
                if shutil.disk_usage(folder).free<=sum(f['size'] for f in files)*1.05+reserve:
                    raise stop('目标盘可用空间不足以合并分卷，保留原件')
                temp=folder/('.joining-'+secrets.token_hex(12))
                with self.library_write():
                    self.app.note(t,'正在无损合并 WMV 并核对音视频轨道和时长' if wmv else '正在无损合并分卷并核对音视频帧数和时长')
                    try:
                        try:
                            duration=join_wmv(paths,temp) if wmv else join_mp4(paths,temp,self.app.state,
                                int(self.env.get('SSD_RESERVE_GIB','20'))*2**30,probes=probes)
                        except (ValueError,KeyError):
                            if wmv:raise
                            temp.unlink(missing_ok=True)
                            require(entries==inputs())
                            return self.separate_mp4(t,paths,entries,stop,probes=probes)
                        require(entries==inputs())
                        with temp.open('rb') as f:os.fsync(f.fileno())
                        pending=(temp.name,json.dumps(entries),self.signature(temp),duration)
                        if hasattr(os,"O_DIRECTORY"):
                            fd=os.open(folder,os.O_DIRECTORY)
                            try:os.fsync(fd)
                            finally:os.close(fd)
                        db.execute('INSERT INTO thunder_merge_pending VALUES(?,?,?,?,?)',(h,*pending))
                    except Exception:
                        temp.unlink(missing_ok=True)
                        raise
                    self.commit_merge(h,folder,dest,entries,pending)
                self.app.note(t,'无损合并完成，已核对 %d 段，合计 %.2f 秒'%(len(files),duration))
            bundle=self.app.download_inventory(t,folder,dest,[dict(name=dest.name,size=dest.stat().st_size,progress=1)])
            bundle['entries'].update(entries)
            self.app.download_bundle=bundle
            return dest
        except MergeError as exc:raise stop(str(exc)) from exc
        except subprocess.TimeoutExpired as exc:raise stop('分卷探测或合并超时，保留原件') from exc
        except subprocess.CalledProcessError as exc:raise stop('分卷处理失败：'+Path(exc.cmd[0]).name+' 返回 '+str(exc.returncode)) from exc
        except OSError as exc:raise stop('分卷读写失败，系统错误 '+str(exc.errno)) from exc
        except (ValueError,KeyError) as exc:raise stop('分卷文件身份、帧数或时长校验失败，保留原件') from exc

    def download(self,t,row,stop):
        if not row['ready']:
            if row['detail'].startswith('错误'):raise stop(row['detail'])
            msg=row['detail'] or '等待迅雷接单'
            if self.online():
                self.app.note(t,msg,row['pct'])
            else:
                last=(msg+' '+str(row['pct'])+'%') if row['tid'] else '尚未接单'
                self.app.note(t,'迅雷助手离线，进度暂停更新。请在虚拟机的迅雷微应用中重新打开 NAS Agent',
                              extra='上次上报：'+last+'，无需重复提交')
            return None
        folder=self.folder(t['h'])
        files=json.loads(row['files'])
        # Completed legacy SSD jobs predate part signatures. Their existing
        # manifest still gates cleanup. Never resume an unsigned partial file.
        if self.direct(t['h']) or self.app.db.execute('SELECT 1 FROM thunder_parts WHERE h=?',(t['h'],)).fetchone():
            for i,item in enumerate(files):
                path=folder/item['name']
                if not path.is_file():raise stop('接收文件丢失，已保留迅雷副本')
                try:self.verify_part(t['h'],path,i)
                except ValueError:raise stop('接收文件变化，已保留迅雷副本')
        if sum(Path(f['name']).suffix.lower() in VIDEO for f in files)>1:
            return self.assembled(t,folder,files,stop)
        video=folder/next(f['name'] for f in files if Path(f['name']).suffix.lower() in VIDEO)
        self.app.download_bundle=self.app.download_inventory(t,folder,video,files)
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
        def check_published():
            movie=dest/proof['name']
            if (movie.parent!=dest or movie.resolve()!=movie or not movie.is_file()
                    or self.app.identity(movie)!=proof['identity']):
                raise stop('入库视频已变化，保留 NAS 下载副本')
            if bundle.get('segments'):
                self.app.check_segments(h,dest,bundle,proof['name'])
        if not src['ack']:
            video=self.download(t,row,stop)
            if self.app.identity(video)!=proof['source']:raise stop('迅雷源文件变化，保留副本')
            self.app.check_download(t,dest,True)
            if db.execute('SELECT 1 FROM thunder_local WHERE h=?',(h,)).fetchone():
                try:self.local_sources(h,json.loads(row['files']))
                except (ValueError,OSError):
                    if not src['authorized']:raise stop('共享 SSD 文件已变化，停止清理')
                    # The agent can unlink just before its ACK arrives. Only
                    # request a saved receipt; never authorize a second delete.
                    self.agent_signal.set()
                    self.app.note(t,'已请求清理，等候迅雷回执')
                    return 'cleanup'
        # Legacy main-only receipts (2) have already released the NAS staging file.
        # The caller re-verifies the indexed destination before every authorization.
        if src['ack'] in (0,2):
            check_published()
            db.execute('UPDATE thunder_source SET authorized=? WHERE h=?',(int(time.time()),h))
            self.agent_signal.set()
            self.app.note(t,'等待迅雷确认清理专属下载目录' if self.online() else
                          'Emby 已入库，迅雷助手离线。请重新打开 NAS Agent，恢复后继续清理副本')
            return 'cleanup'
        if src['ack']!=1:
            reason=row['detail'] if str(row['detail']).startswith('清理未通过') else '迅雷任务身份或文件不符'
            raise stop(reason+'，已保留副本')
        if folder.exists():
            # The receipt may have arrived minutes after the first verification.
            # Validate all remaining copies before unlinking even the first one.
            for item in folder.iterdir():
                if (item.is_symlink() or not item.is_file() or
                        bundle['entries'].get(item.name)!=self.app.identity(item)):
                    raise stop('NAS 下载副本变化，停止清理')
            for out,name in bundle['subs'].items():
                path=folder/name
                sub=dest/out
                if path.parent!=folder or name not in bundle['entries'] or sub.parent!=dest:
                    raise stop('字幕清单不匹配，保留 NAS 下载副本')
                if path.exists() and (sub.is_symlink() or not sub.is_file()
                        or self.app.file_hash(sub)!=self.app.file_hash(path)):
                    raise stop('入库字幕已变化，保留 NAS 下载副本')
            check_published()
            for name,sig in bundle['entries'].items():
                path=folder/name
                if path.parent!=folder or path.is_symlink():raise stop('副本路径不安全')
                if path.exists():
                    if self.app.identity(path)!=sig:raise stop('副本已变化，停止清理')
                    path.unlink()
            folder.rmdir()
        return 'done'

    def magnet_metadata_only(self,h):
        def fail(exc):raise exc
        try:
            folder=self.local_root()/h
            if not folder.is_dir() or folder.resolve()!=folder:return False
            torrent=False
            for parent,dirs,files in os.walk(folder,onerror=fail):
                if any((Path(parent)/d).is_symlink() for d in dirs):return False
                for name in files:
                    path=Path(parent)/name
                    st=path.lstat()
                    if not stat.S_ISREG(st.st_mode):return False
                    if name.lower()==h+'.torrent':torrent=True
                    elif path.suffix.lower()!='.txt' or st.st_size>4096:return False
            if not torrent:return False
        except (OSError,ValueError,RuntimeError):return False
        return True

    def requeue_empty_magnet(self,h):
        # An ordinary retry just polls the same failed Thunder ID. Reissue
        # only when both the receipt and the dedicated SMB folder are empty
        # of media. Never unlink anything or detach a partially written file.
        if not self.share or not re.fullmatch('[0-9a-f]{40}',h):return False
        db=self.app.db
        failed=db.execute("""SELECT j.nonce,j.tid FROM thunder_jobs j JOIN tasks t USING(h)
            JOIN thunder_space b USING(h) JOIN thunder_source s USING(h)
            WHERE j.h=? AND t.phase='waiting' AND t.error=j.detail AND j.detail IN (?,?)
            AND j.tid!='' AND j.files='' AND j.ready=0 AND j.pct=0
            AND b.received=0 AND b.finished=0 AND coalesce(s.uri,'')='' AND s.ack=0 AND s.authorized=0
            AND NOT EXISTS(SELECT 1 FROM thunder_parts WHERE h=j.h)
            AND NOT EXISTS(SELECT 1 FROM thunder_local WHERE h=j.h)
            AND NOT EXISTS(SELECT 1 FROM thunder_yields WHERE h=j.h AND state='issued')""",
            (h,'错误：迅雷报告磁力下载失败，请检查迅雷中的任务详情',
             '错误：未找到唯一可回传的完整主视频，请检查文件列表')).fetchone()
        if not failed:return False
        if not self.magnet_metadata_only(h):return False
        return bool(self._renew_empty(h,'requeue-magnet'))

    def retry(self,h):
        db=self.app.db
        with self.lock:
            # Offer one more status check after manual retry or cancellation.
            # A fresh timestamp never grants a second create for this nonce.
            db.execute("""UPDATE thunder_creations SET stamp=? WHERE h=? AND EXISTS(
                SELECT 1 FROM thunder_jobs j JOIN tasks t USING(h)
                WHERE j.h=thunder_creations.h AND j.nonce=thunder_creations.nonce
                  AND j.tid='' AND (t.phase='cancelled' OR (t.phase='waiting' AND t.error!='')))""",
                (int(time.time()),h))
            db.execute("""UPDATE thunder_jobs SET detail='' WHERE h=? AND ready=0 AND detail LIKE '错误%'
                AND EXISTS(SELECT 1 FROM tasks WHERE h=? AND (phase='cancelled' OR (phase='waiting' AND error!='')))""",(h,h))
            # Never reuse a previous deletion permit. A positive acknowledgement
            # survives retries so that NAS cleanup can resume without deleting twice.
            db.execute("""UPDATE thunder_source SET ack=0,authorized=CASE
                WHEN ack=0 AND authorized>0 AND EXISTS(SELECT 1 FROM thunder_local l WHERE l.h=thunder_source.h)
                THEN 1 ELSE 0 END WHERE h=? AND ack IN (-1,0)
                AND EXISTS(SELECT 1 FROM tasks WHERE h=? AND phase='cleanup' AND error!='')""",(h,h))

    def reservation_rows(self):
        return self.app.db.execute('''SELECT j.h,j.tid,j.detail,coalesce(s.estimate,8589934592) size,
            EXISTS(SELECT 1 FROM thunder_offers o WHERE o.h=j.h AND o.nonce=j.nonce) offered,
            coalesce(s.received,0) received FROM thunder_jobs j JOIN tasks t USING(h)
            LEFT JOIN thunder_space s USING(h) WHERE t.phase='waiting' AND t.error=''
            AND j.ready=0 AND j.files='' AND coalesce(s.finished,0)=0
            AND NOT EXISTS(SELECT 1 FROM thunder_yields y WHERE y.h=t.h AND y.confirmed=1)
            ORDER BY j.tid!='' DESC,t.rowid''').fetchall()

    def reservations(self,p,now):
        db=self.app.db
        held=p.get('held',{})
        free=p['free']
        require(type(free)==int and free>=0 and isinstance(held,dict))
        require(all(type(v)==int and v>=0 for v in held.values()))
        floor=int(self.env.get('SSD_RESERVE_GIB','20'))*2**30
        budget=free+sum(held.values())-floor
        rows=self.reservation_rows()
        wanted={}
        previous=self.holds
        self.holds=set()
        self.hold_time=now
        pending=sum(self.outstanding(r['h'],r['size'],r['received']) for r in rows
                    if r['tid'] and not r['detail'].startswith('错误'))
        if self.share:
            # Allocation may have grown since the initial free-space sample.
            budget=min(budget,self.local_free()+sum(held.values())-floor)
        budget-=pending
        # An offer can be in flight or its acknowledgement lost. Charge it
        # before new jobs, but don't allocate its bytes again on the SMB disk.
        if self.share:
            for r in rows:
                if not r['tid'] and r['offered'] and not r['detail'].startswith('错误'):
                    budget-=self.hold_size(r['size'])
                    self.holds.add(r['h'])
        blocked=set()
        for r in rows:
            if r['detail'].startswith('错误'):continue
            h=r['h']
            if r['tid'] or (self.share and r['offered']):continue
            amount=self.hold_size(r['size'])
            if amount<=budget:
                budget-=amount
                wanted[h]=amount
                if held.get(h)==amount:self.holds.add(h)
                msg='迅雷已预留空间，等待接单' if h in self.holds else '正在预留迅雷下载空间'
            else:
                msg='迅雷下载盘可用空间不足，等待释放'
                if h not in held:blocked.add(h)
            if msg!=r['detail']:db.execute('UPDATE thunder_jobs SET detail=? WHERE h=?',(msg,h))
        self.space_plan=(now,budget,blocked) if self.share and blocked else None
        if self.holds-previous:self.agent_signal.set()
        return dict(wanted=wanted,floor=floor)

    def local_root(self):
        root=Path(self.share)
        require(root.is_absolute() and root.is_dir() and root.resolve()==root and root.parent!=root)
        return root

    def local_reservations(self,now):
        # The downloader cannot create holds on behalf of other tasks. Samba
        # hides .bridge-space. The project quota and SSD floor are independent.
        db=self.app.db
        if not self.local_dirty and not db.execute("""SELECT 1 FROM thunder_jobs j JOIN tasks t USING(h)
            WHERE t.phase='waiting' AND t.error='' AND j.tid='' AND j.ready=0 LIMIT 1""").fetchone():
            return
        self.local_dirty=True
        root=self.local_root()
        space=root/'.bridge-space'
        space.mkdir(mode=0o700,exist_ok=True)
        require(space.resolve()==space)
        held={}
        for file in space.iterdir():
            if not re.fullmatch(r'[0-9a-f]{40}\.hold',file.name):continue
            st=file.lstat()
            self.stat_signature(st)
            if st.st_blocks*512<st.st_size:
                file.unlink()
                continue
            held[file.stem]=st.st_size
        free=self.local_free()
        plan=self.reservations(dict(held=held,free=free),now)['wanted']
        for h,size in held.items():
            if plan.get(h)!=size:(space/(h+'.hold')).unlink()
        for h,size in plan.items():
            require(re.fullmatch('[0-9a-f]{40}',h))
            folder=root/h
            if not folder.exists():
                folder.mkdir(mode=0o770)
                os.chmod(folder,0o770,follow_symlinks=False)
            require(folder.resolve()==folder and folder.is_dir())
            if held.get(h)==size:continue
            path=space/(h+'.hold')
            with path.open('xb') as file:
                try:os.posix_fallocate(file.fileno(),0,size)
                except OSError:
                    path.unlink()
                    raise
            self.holds.add(h)
            db.execute("UPDATE thunder_jobs SET detail='NAS SSD 已预留空间，等待迅雷接单' WHERE h=?",(h,))
        self.local_dirty=bool(plan)

    def variant_inventory(self,h):
        require(re.fullmatch('[0-9a-f]{40}',h))
        root=self.local_root()/h
        require(root.is_dir() and root.resolve()==root)
        def fail(exc):raise exc
        files={}
        for folder,dirs,names in os.walk(root,onerror=fail):
            require(len(Path(folder).relative_to(root).parts)<=3 and len(files)+len(names)<=128)
            for name in dirs:require(not (Path(folder)/name).is_symlink())
            for name in names:
                f=Path(folder)/name
                st=f.lstat()
                files[str(f.relative_to(root))]=[self.stat_signature(st),st.st_ctime_ns,st.st_size]
        return files

    def verify_variants(self,h,code,total):
        import subprocess
        require(re.fullmatch(r'\d{6}-\d{3}|[A-Z]{2,10}-\d{3,5}',code))
        files=self.variant_inventory(h)
        videos={}
        size=0
        for rel,entry in files.items():
            f=Path(rel)
            if f.name.lower()==h+'.torrent':continue
            size+=entry[2]
            match=re.fullmatch('('+re.escape(code)+r'(?:-carib)?)-(720|1080)p\.mp4',f.name,re.I)
            if not match:
                require(f.suffix.lower() in ('.txt','.mht','.url','.jpg','.png','.nfo') and entry[2]<2**22)
                continue
            height=int(match[2])
            require(height not in videos)
            videos[height]=(rel,match[1],entry)
        require(size==total and set(videos)=={720,1080})
        hi,lo=videos[1080],videos[720]
        require(hi[1]==lo[1] and Path(hi[0]).parent==Path(lo[0]).parent and hi[2][2]>lo[2][2])
        durations=[]
        for height,(rel,_,entry) in videos.items():
            with self.local_open(self.local_root()/h,[rel,*entry[:2]]) as stream:
                fd=stream.fileno()
                data=subprocess.check_output(['ffprobe','-v','error','-protocol_whitelist','file','-f','mov',
                    '-select_streams','v:0','-show_entries','stream=height,width,duration:format=duration',
                    '-of','json','/proc/self/fd/'+str(fd)],pass_fds=(fd,),timeout=6,stderr=subprocess.DEVNULL)
                meta=json.loads(data)
                video=meta['streams'][0]
                duration=float(video['duration'])
                require(video['height']==height and video['width']==height*16//9 and
                        300<=duration<=86400 and abs(float(meta['format']['duration'])-duration)<2)
                durations.append(duration)
        require(abs(durations[0]-durations[1])<=min(35,min(durations)*.02))
        # Two independent samples must align at the same offset. Duration
        # alone cannot distinguish alternate cuts or two unrelated parts.
        self.compare_editions(h,hi,lo,min(durations))
        return files,dict(name=Path(hi[0]).name,size=hi[2][2])

    def compare_editions(self,h,hi,lo,length):
        import array,math,subprocess
        def envelope(source,start,seconds):
            rel,_,entry=source
            with self.local_open(self.local_root()/h,[rel,*entry[:2]]) as stream:
                fd=stream.fileno()
                data=subprocess.check_output(['ffmpeg','-v','error','-protocol_whitelist','file','-f','mov',
                    '-ss',str(start),'-i','/proc/self/fd/'+str(fd),'-t',str(seconds),'-vn','-ac','1',
                    '-ar','4000','-f','s16le','-'],pass_fds=(fd,),timeout=8,stderr=subprocess.DEVNULL)
            samples=array.array('h',data)
            require(len(samples)>=seconds*4000-400)
            return [math.log1p(sum(map(abs,samples[i:i+200]))) for i in range(0,len(samples)-199,200)]
        def norm(a):
            mean=sum(a)/len(a)
            scale=sum((x-mean)**2 for x in a)**.5
            return [(x-mean)/(scale or 1) for x in a]
        offsets=[]
        for start in (int(length/3),int(length*2/3)):
            a=norm(envelope(hi,start,12))
            b=envelope(lo,start-36,84)
            score,offset=max((sum(x*y for x,y in zip(a,norm(b[i:i+len(a)]))),i)
                             for i in range(len(b)-len(a)+1))
            require(score>=.85)
            offsets.append(offset)
        require(abs(offsets[0]-offsets[1])<=2)

    def retry_variants(self,h):
        # Only a deliberate panel retry on a completed SMB torrent. Keep the
        # entire source tree pinned until Emby has verified the published file.
        if not self.share:return False
        db=self.app.db
        sql="""SELECT t.code,j.nonce,j.tid,f.received FROM tasks t JOIN thunder_jobs j USING(h)
            JOIN thunder_source s USING(h) JOIN thunder_failure_observations f USING(h,nonce,tid)
            WHERE t.h=? AND t.phase='waiting' AND t.error=j.detail AND j.detail=?
            AND j.tid!='' AND j.files='' AND j.ready=0 AND f.status='done' AND f.received>0
            AND coalesce(s.uri,'')='' AND s.ack=0 AND s.authorized=0
            AND NOT EXISTS(SELECT 1 FROM thunder_parts WHERE h=t.h)
            AND NOT EXISTS(SELECT 1 FROM thunder_local WHERE h=t.h)
            AND NOT EXISTS(SELECT 1 FROM thunder_yields WHERE h=t.h AND state='issued')"""
        args=(h,'错误：未找到唯一可回传的完整主视频，请检查文件列表')
        job=db.execute(sql,args).fetchone()
        if not job:return False
        import subprocess
        try:files,main=self.verify_variants(h,job[0],job[3])
        except (OSError,ValueError,KeyError,IndexError,TypeError,subprocess.SubprocessError):return False
        with self.lock:
            require(db.execute(sql,args).fetchone()==job and self.variant_inventory(h)==files)
            db.execute('SAVEPOINT variant_retry')
            try:
                db.execute("INSERT INTO thunder_variants VALUES(?,?,?,?,?)",
                           (h,job[1],job[2],secrets.token_hex(16),json.dumps(files,sort_keys=True)))
                self.receive(dict(op='plan',files=[main],mainOnly=True),None,self.row(h),time.monotonic(),None)
                db.execute("UPDATE tasks SET error='' WHERE h=?",(h,))
                db.execute("UPDATE thunder_space SET finished=? WHERE h=?",(time.time_ns(),h))
            except BaseException:
                db.execute('ROLLBACK TO variant_retry')
                raise
            finally:db.execute('RELEASE variant_retry')
        self.app.wake.set()
        return True

    def variant_cleanup(self,p,variant):
        db=self.app.db
        h=variant['h']
        job=db.execute("""SELECT s.authorized FROM tasks t JOIN thunder_jobs j USING(h)
             JOIN thunder_source s USING(h) JOIN thunder_variants v USING(h,nonce,tid)
             WHERE t.h=? AND t.phase='cleanup' AND t.error='' AND j.ready=1 AND s.ack=0
             AND s.authorized>0 AND NOT EXISTS(SELECT 1 FROM thunder_jobs WHERE tid=j.tid AND h<>j.h)""",(h,)).fetchone()
        if not job:return {}
        if p['op']=='deleteCheck':
            if p.get('switchDelete') is not True or not 0<=time.time()-job[0]<45:return {}
            if self.variant_inventory(h)!=json.loads(variant['inventory']):return {}
            return dict(allowed=True,wholeTask=True)
        cleared=p.get('result') in ('deleted','missing') and self.cleared_folder(h)
        db.execute("UPDATE thunder_source SET ack=? WHERE h=?",(1 if cleared else -1,h))
        self.app.wake.set()
        return dict(accepted=True)

    def verify_companions(self,folder,entries):
        import subprocess
        # Probe open descriptors only. Never follow paths from a container.
        require(len(entries)==3 and len({Path(e[0]).parent for e in entries})==1)
        for i,entry in enumerate(entries):
            with self.local_open(folder,entry) as stream:
                fd=stream.fileno()
                try:
                    data=subprocess.check_output(['ffprobe','-v','error','-protocol_whitelist','file',
                        '-f','mov','-select_streams','v:0','-show_entries','stream=duration:format=duration',
                        '-of','json','/proc/self/fd/'+str(fd)],pass_fds=(fd,),timeout=15,stderr=subprocess.DEVNULL)
                    info=json.loads(data)
                    seconds=float(info['format']['duration'])
                    video=float(info['streams'][0]['duration'])
                    require(abs(seconds-video)<2 and (1800<=seconds<=86400 if i==0 else 0<seconds<=60))
                except (subprocess.SubprocessError,ValueError,KeyError,IndexError,TypeError) as exc:
                    raise ValueError('unverified short clips') from exc

    def local_sources(self,h,files):
        # Search only this task's tree. Pin the full manifest before the first
        # byte is copied. Never join a previous prefix to a replacement file.
        require(re.fullmatch('[0-9a-f]{40}',h))
        folder=self.local_root()/h
        require(folder.resolve()==folder and folder.is_dir())
        found={}
        def fail(exc):raise exc
        count=0
        for path,dirs,names in os.walk(folder,onerror=fail):
            count+=len(dirs)+len(names)
            require(count<=4096)
            for name in dirs:require(not (Path(path)/name).is_symlink())
            for name in names:
                item=Path(path)/name
                st=item.lstat()
                sig=self.stat_signature(st)
                key=name.casefold(),st.st_size
                found[key]=None if key in found else [str(item.relative_to(folder)),sig,st.st_ctime_ns]
        companions=files[0].get('companions',[]) if files else []
        entries=[found.get((f.get('original',f['name']).casefold(),f['size'])) for f in files+companions]
        require(all(entries) and len({e[0] for e in entries})==len(entries))
        raw=json.dumps(entries)
        db=self.app.db
        old=db.execute('SELECT manifest FROM thunder_local WHERE h=?',(h,)).fetchone()
        if old:require(raw==old[0])
        else:
            require(not db.execute('SELECT 1 FROM thunder_parts WHERE h=?',(h,)).fetchone())
            if companions:self.verify_companions(folder,entries)
            db.execute('INSERT INTO thunder_local VALUES(?,?)',(h,raw))
        return folder,entries

    @contextmanager
    def local_open(self,folder,entry):
        rel,sig,ctime=entry
        fd=os.open(folder,os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            for part in Path(rel).parts[:-1]:
                child=os.open(part,os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
                os.close(fd)
                fd=child
            with os.fdopen(os.open(Path(rel).name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd),'rb') as stream:
                def check():
                    st=os.fstat(stream.fileno())
                    require(self.stat_signature(st)==sig and st.st_ctime_ns==ctime)
                check()
                yield stream
                check()
        finally:os.close(fd)

    def recover_local_batch(self,h,files,folder,entries):
        # A crash between fsync and the checkpoint can leave one extra batch.
        # Trust neither the old prefix nor the tail without a byte comparison.
        db=self.app.db
        target=self.folder(h)
        for i,f in enumerate(files):
            path=target/('.part-'+str(i))
            if not path.exists():continue
            record=db.execute('SELECT sig FROM thunder_parts WHERE h=? AND idx=?',(h,i)).fetchone()
            st=path.lstat()
            sig=self.stat_signature(st)
            if not record or record[0]==sig:continue
            dev,ino,size,_=map(int,record[0].split(':'))
            require((dev,ino)==(st.st_dev,st.st_ino) and 0<=size<st.st_size<=min(size+BATCH,f['size']))
            with self.local_open(folder,entries[i]) as source,open(path,'rb',opener=lambda p,flags:os.open(p,flags|os.O_NOFOLLOW)) as part:
                require(self.stat_signature(os.fstat(part.fileno()))==sig)
                left=st.st_size
                while left:
                    data=part.read(min(left,MAX))
                    require(data and data==source.read(len(data)))
                    left-=len(data)
                os.fsync(part.fileno())
            self.local_sources(h,files)
            require(self.signature(path)==sig and path.stat().st_ctime_ns==st.st_ctime_ns)
            require(db.execute('UPDATE thunder_parts SET sig=? WHERE h=? AND idx=? AND sig=?',
                               (sig,h,i,record[0])).rowcount==1)

    def copy_local(self,*,seconds=None):
        if not self.share:return
        with self.lock:
            h=self.transfer_head()
            if not h:return
            row=self.row(h)
            if not row['files'] or not self.writer.acquire(False):return
        try:
            files=json.loads(row['files'])
            variant=self.app.db.execute('SELECT inventory FROM thunder_variants WHERE h=?',(h,)).fetchone()
            if variant:require(self.variant_inventory(h)==json.loads(variant[0]))
            folder,entries=self.local_sources(h,files)
            # A restart can land between persisting a plan and creating its
            # receive directory. Never recreate a path that held signed data.
            target=self.folder(h)
            if not target.exists():
                require(not self.app.db.execute('SELECT 1 FROM thunder_parts WHERE h=?',(h,)).fetchone())
            self.init_receive(target,bool(self.direct(h)))
            self.recover_local_batch(h,files,folder,entries)
            deadline=time.monotonic()+seconds if seconds is not None else None
            request=dict(h=h,op='next',batch=True)
            q=self.receive(request,None,row,time.monotonic(),None,local=True)
            while not q.get('done'):
                index=q['index']
                with self.local_open(folder,entries[index]) as stream:
                    stream.seek(q['offset'])
                    while not q.get('done') and q['index']==index:
                        data=stream.read(q['batchSize'])
                        require(len(data)==q['batchSize'])
                        st=os.fstat(stream.fileno())
                        require(self.stat_signature(st)==entries[index][1] and st.st_ctime_ns==entries[index][2])
                        request.update(op='chunk',index=index,offset=q['offset'])
                        current=self.row(h)
                        require(current['files']==row['files'] and not current['ready'] and
                            self.app.db.execute("SELECT 1 FROM tasks WHERE h=? AND phase='waiting' AND error=''",(h,)).fetchone())
                        q=self.receive(request,data,current,time.monotonic(),None,local=True)
                        del data
                        # Only yield after fsync and the durable part receipt. The
                        # pinned transfer stays at the head while the scheduler runs.
                        if deadline is not None and not q.get('done') and time.monotonic()>=deadline:
                            self.app.wake.set()
                            return
            # Give the scheduler one pass before the next SMB plan can
            # reserve the writer. Otherwise completed movies can starve.
            if seconds is not None:self.publication_turn=True
        except (OSError,ValueError,KeyError,IndexError,TypeError) as exc:
            reason='共享文件发生变化或与清单不符'
            if isinstance(exc,OSError):reason='共享或目标盘读写失败 (errno %s)'%exc.errno
            elif str(exc)=='unverified short clips':reason='短片时长或主视频未通过核对'
            self.app.db.execute("UPDATE thunder_jobs SET detail=?,ready=0 WHERE h=? AND detail NOT LIKE '错误%'",
                ('错误：'+reason+'，已保留下载文件',h))
            self.app.wake.set()
        finally:
            self.writer.release()
            self.agent_signal.set()

    def transfer_head(self):
        row=self.app.db.execute('''SELECT j.h FROM thunder_jobs j JOIN tasks t USING(h)
          LEFT JOIN thunder_space s USING(h) WHERE t.phase='waiting' AND t.error=''
          AND j.ready=0 AND (j.files!='' OR s.finished>0) AND j.detail NOT LIKE '错误%'
          ORDER BY j.files='' ASC,s.finished,t.rowid LIMIT 1''').fetchone()
        return row[0] if row else None

    def transfer_turn(self,h):
        return not self.publication_turn and not self.writer.locked() and self.transfer_head() in (None,h)

    def dispatch(self,p,data,*,received_digest=None):
        db=self.app.db
        now=time.monotonic()
        if self.share:
            require(p['op'] not in ('next','chunk','verify','worker','reserve','fallback') and not data)
        if p['op'] in ('deleteCheck','deleteReceipt'):return self.deletion(p)
        if p['op']=='failureAuditPlan':return self.failure_audit_plan()
        if p['op']=='failureAuditReport':return self.failure_audit_report(p)
        if p['op']=='failureAuditDiscover':return self.failure_audit_report(p,True)
        if p['op']=='reserve':return self.reservations(p,now)
        if p['op']=='worker':
            self.worker_seen=now
            h,self.offer=self.offer,None
            if not h:
                # Resume an explicitly reconciled legacy manifest using the native
                # worker only. Old desktop clients only know about the largest file.
                rows=db.execute("""SELECT j.h,j.files FROM thunder_jobs j JOIN tasks t USING(h)
                    WHERE j.ready=0 AND j.files!='' AND t.phase='waiting' AND t.error=''
                    AND j.detail NOT LIKE '错误%'""")
                for item in rows:
                    if not json.loads(item['files'])[0].get('recovery') or not self.transfer_turn(item['h']):continue
                    key=item['h']
                    if key in self.leases and now<self.leases[key][1]:continue
                    h=key
                    db.execute("UPDATE thunder_jobs SET detail='正在补传剩余分卷' WHERE h=?",(h,))
                    break
            if not h:return {}
            row=self.row(h)
            if not row or row['ready'] or row['detail'].startswith('错误') or not row['files'] or not db.execute("SELECT 1 FROM tasks WHERE h=? AND phase='waiting' AND error=''",(h,)).fetchone():return {}
            token=secrets.token_hex(16)
            self.leases[h]=(token,now+45)
            return dict(h=h,nonce=row['nonce'],tid=row['tid'],files=json.loads(row['files']),lease=token)
        if p['op']=='verify':
            require(len(data)==MAX and hashlib.sha256(data).hexdigest()==p['digest'])
            return dict(verified=True)
        if p['op']=='control':return self.control(p,now)
        if not p.get('lease'):
            returning=p['op']=='poll' and not self.online()
            self.last=now
            if returning:self.app.wake.set()
        if p['op']=='poll':
            many=p.get('many') is True
            capable=many and p.get('slowQueue') is True
            if many:self.switch_agent=now if p.get('switchDelete') is True and p.get('deleteV1') is True else None
            if many and p.get('pauseStatus') is True:self.slow_client=now
            self.samples={h:v for h,v in self.samples.items() if now-v['seen']<=25}
            if self.share:
                require(many)
                if not self.native_allocation:
                    try:self.local_reservations(now)
                    except (ValueError,OSError):
                        self.holds.clear()
                        self.local_dirty=True
                        db.execute("""UPDATE thunder_jobs SET detail='NAS 共享目录或预留空间不可用，暂停派发'
                            WHERE tid='' AND detail NOT LIKE '错误%' AND h IN
                            (SELECT h FROM tasks WHERE phase='waiting' AND error='')""")
            jobs=[]
            stamp=int(time.time())
            pending=db.execute('''SELECT j.*,s.authorized,l.h AS shared FROM thunder_jobs j JOIN tasks t USING(h)
                JOIN thunder_source s USING(h) LEFT JOIN thunder_local l USING(h)
                WHERE t.phase='cleanup' AND t.error='' AND s.ack IN (0,2) AND j.ready=1
                AND s.authorized>0 AND s.authorized<=? AND (s.authorized>=? OR l.h IS NOT NULL)
                ORDER BY t.rowid''',(stamp,stamp-45))
            for item in pending:
                files=json.loads(item['files'])
                if item['shared']:
                    try:self.local_sources(item['h'],files)
                    except (ValueError,OSError):files=[]
                    if files and item['authorized']<stamp-45:continue
                variant=db.execute('SELECT token FROM thunder_variants WHERE h=? AND nonce=? AND tid=?',
                    (item['h'],item['nonce'],item['tid'])).fetchone()
                if variant:
                    if many and p.get('switchDelete') is True and p.get('deleteV1') is True:
                        jobs.append(dict(action='deleteV1',h=item['h'],nonce=item['nonce'],tid=item['tid'],
                                         historical=2,wholeTask=True,ed2k=0,token=variant[0]))
                    continue
                job=dict(action='cleanup',h=item['h'],nonce=item['nonce'],tid=item['tid'],files=files)
                if not files:job['receiptOnly']=True
                jobs.append(job)
                if not many:return jobs[0]
            rows=db.execute('''SELECT j.*,s.uri,coalesce(b.finished,0) AS finished,c.stamp AS issued_at
                FROM thunder_jobs j JOIN tasks t USING(h)
                LEFT JOIN thunder_source s USING(h)
                LEFT JOIN thunder_space b USING(h)
                LEFT JOIN thunder_creations c ON c.h=j.h AND c.nonce=j.nonce AND j.tid=''
                WHERE t.phase='waiting' AND t.error='' AND j.ready=0 AND j.detail NOT LIKE '错误%'
                ORDER BY t.rowid''').fetchall()
            # Once a download is complete the NAS knows its write order. Don't
            # ask the desktop to re-read every completed torrent's manifest.
            head=self.transfer_head() if many and any(r['finished'] for r in rows) else None
            issued={r['h']:r for r in db.execute("SELECT * FROM thunder_yields WHERE state='issued'")}
            for row in rows:
                if row['h'] in issued:
                    item=issued[row['h']]
                    if item['nonce']!=row['nonce'] or item['tid']!=row['tid']:continue
                    if item['confirmed']:
                        if now>=self.recheck_at.get(row['h'],0):
                            self.yield_receipt(dict(item,deleted=True))
                    elif capable:
                        jobs.append(dict(action='yieldReceipt',h=item['h'],nonce=item['nonce'],tid=item['tid'],permit=item['permit']))
                    continue
                if self.share and row['files']:continue
                if self.share and row['issued_at'] is not None and stamp-row['issued_at']>60:
                    self.expire_creation(row)
                    continue
                if many and row['tid']:
                    lease=self.leases.get(row['h'])
                    if lease and now<lease[1]:continue
                    if row['finished'] and head and row['h']!=head:continue
                if row['files'] and json.loads(row['files'])[0].get('recovery'):continue
                if not row['tid'] and many and not self.native_allocation:
                    if self.hold_time is None or now-self.hold_time>12:
                        if row['detail']!='等待迅雷磁盘预留程序上线':
                            db.execute("UPDATE thunder_jobs SET detail='等待迅雷磁盘预留程序上线' WHERE h=?",(row['h'],))
                        continue
                    if row['h'] not in self.holds:continue
                if self.share and not row['tid']:
                    if p.get('createV1') is not True:
                        if row['detail']!='等待支持防重复创建的迅雷助手上线':
                            db.execute("UPDATE thunder_jobs SET detail='等待支持防重复创建的迅雷助手上线' WHERE h=?",(row['h'],))
                        continue
                    h=row['h']
                    require(re.fullmatch('[0-9a-f]{40}',h))
                    try:
                        root=self.local_root()
                        folder=root/h
                        if self.native_allocation and not folder.exists():
                            folder.mkdir(mode=0o770)
                            os.chmod(folder,0o770,follow_symlinks=False)
                        require(folder.is_dir() and folder.resolve()==folder)
                        if not db.execute('SELECT 1 FROM thunder_offers WHERE h=? AND nonce=?',(h,row['nonce'])).fetchone():
                            if not self.native_allocation:
                                hold=root/'.bridge-space'/(h+'.hold')
                                if not hold.is_file() or hold.is_symlink():continue
                                hold.unlink()
                            db.execute('INSERT INTO thunder_offers VALUES(?,?)',(h,row['nonce']))
                            db.execute("UPDATE thunder_jobs SET detail='等待迅雷接单' WHERE h=?",(h,))
                    except (ValueError,OSError,RuntimeError):
                        if row['detail']!='下载目录不可用，请检查共享路径和权限':
                            db.execute("UPDATE thunder_jobs SET detail='下载目录不可用，请检查共享路径和权限' WHERE h=?",(h,))
                        continue
                job=dict(h=row['h'],nonce=row['nonce'],tid=row['tid'],ed2k=row['uri'])
                if self.share and not row['tid']:
                    job['createOnce']=True
                    job['previousClaims']=[x[0] for x in db.execute(
                        'SELECT nonce FROM thunder_offers WHERE h=? AND nonce<>? ORDER BY rowid DESC',(h,row['nonce']))]
                if self.share and not row['uri']:job['probeClips']=True
                jobs.append(job)
            if many and p.get('deleteV1') is True:
                request=db.execute("""SELECT h,nonce,tid,ed2k,token,historical FROM thunder_deletions
                    WHERE state='pending' AND (historical NOT IN (2,3) OR ?)
                    ORDER BY stamp,rowid LIMIT 1""",(int(p.get('switchDelete') is True),)).fetchone()
                if request:
                    job=dict(request,action='deleteV1')
                    if job['historical']==3:
                        # Older agents can delete running tasks via the guarded switch
                        # path, but will decline an already completed main file.
                        job.update(historical=2,wholeTask=True)
                    jobs.insert(0,job)
            if many:return dict(jobs=jobs,failureAudit=True) if p.get('failureAudit') is True else dict(jobs=jobs)
            return jobs[0] if jobs else {}
        h=p['h']
        row=self.row(h)
        if p['op']=='yieldReceipt':return self.yield_receipt(p)
        if p['op']=='cleaned':
            require(row and row['ready'] and p['tid']==row['tid'] and p['nonce']==row['nonce'])
            if p.get('deleted') is True and db.execute("SELECT 1 FROM thunder_source WHERE h=? AND ack=1",(h,)).fetchone():
                return {}
            require(db.execute("SELECT 1 FROM tasks WHERE h=? AND phase='cleanup' AND error=''",(h,)).fetchone())
            require(db.execute('UPDATE thunder_source SET ack=? WHERE h=? AND authorized>0 AND ack IN (0,2)',
                        (1 if p.get('deleted') is True else -1,h)).rowcount==1)
            if p.get('deleted') is not True:
                reasons={'receipt':'缺少删除回执','claim_missing':'Agent 缺少本地接单记录',
                         'claim_changed':'Agent 接单记录不一致','missing':'未找到原迅雷任务',
                         'detail':'无法读取迅雷任务','identity':'迅雷任务编号不一致',
                         'incomplete':'迅雷任务尚未完成','folder':'下载目录不符',
                         'unsafe':'文件列表不完整或路径不安全','series':'存在未核对的视频或分卷',
                         'subtitle':'存在未核对的字幕','manifest':'文件名、大小或完成状态不符',
                         'refused':'迅雷未确认删除'}
                reason=reasons.get(str(p.get('reason')),'任务身份或文件不符')
                db.execute('UPDATE thunder_jobs SET detail=? WHERE h=?',('清理未通过 · '+reason,h))
            self.app.wake.set()
            return {}
        require(row and not row['ready'] and row['nonce']==p['nonce'])
        if row['detail']==CREATE_PENDING:self.late_creation(row,p)
        else:require(not row['detail'].startswith('错误'))
        require(db.execute("SELECT 1 FROM tasks WHERE h=? AND phase='waiting' AND error=''",(h,)).fetchone())
        tid=str(p.get('tid',''))
        require(not row['tid'] or tid==row['tid'])
        require(not db.execute("SELECT 1 FROM thunder_yields WHERE h=? AND state='issued'",(h,)).fetchone())
        if self.share and row['files'] and p['op'] in ('progress','error','finish'):
            return dict(turn=False)
        if p['op']=='createCheck':return self.create_once(h,row)
        if p['op']=='yieldPermit':return self.authorize_yield(p,now)
        if p['op']!='progress':
            self.samples.pop(h,None)
            if p['op'] in ('finish','error'):
                db.execute('DELETE FROM thunder_pauses WHERE h=? AND nonce=? AND tid=?',(h,p['nonce'],tid))
        if p['op']=='error':
            # Do not copy arbitrary client messages or resource URLs into the panel.
            reason=p.get('reason')
            received=p.get('received')
            known=type(received)==int and 0<=received<2**50
            if known and received:
                db.execute('UPDATE thunder_space SET received=? WHERE h=? AND received<?',(received,h,received))
            if reason=='storage' and not row['tid']:
                # Explicit SDK rejection only. A timeout does not release the permit.
                db.execute('DELETE FROM thunder_creations WHERE h=? AND nonce=?',(h,row['nonce']))
            messages={'duplicate':'同一下载目录已有任务或文件，已阻止重复创建，请核对迅雷',
                      'ed2k':'迅雷报告 ED2K 下载失败，请检查迅雷中的任务详情',
                      'multipart':'检测到分卷正片，不能只传最大文件，已保留全部下载',
                      'torrent':'迅雷报告磁力下载失败，请检查迅雷中的任务详情',
                      'missing':'迅雷任务已不存在或编号已变化，请核对原任务',
                      'detail':'连续无法读取迅雷任务详情，请检查迅雷后重试',
                      'transfer':'连续回传失败，请检查下载文件、接收盘空间和网络后重试',
                      'path':'迅雷下载路径与任务目录不符，已停止回传',
                      'files':'未找到唯一可回传的完整主视频，请检查文件列表',
                      'storage':'迅雷无法创建下载目录，请检查下载盘空间和目录权限',
                      'pending':CREATE_PENDING.removeprefix('错误：')}
            msg=messages.get(reason if isinstance(reason,str) else '', '迅雷任务异常或文件不明确，请核对后重试')
            if reason=='torrent' and known and received==0 and row['tid'] and row['pct']==0:
                if db.execute("""SELECT 1 FROM thunder_source JOIN thunder_space USING(h)
                    WHERE h=? AND coalesce(uri,'')='' AND received=0""",(h,)).fetchone():
                    msg=EMPTY_MAGNET.removeprefix('错误：')
            if reason=='ed2k' and row['tid'] and known and received==0:
                src=db.execute('SELECT uri,received FROM thunder_source JOIN thunder_space USING(h) WHERE h=?',(h,)).fetchone()
                if (src and src['uri'] and src['received']==0 and row['pct']==0 and
                        p.get('total') in (None,0,int(src['uri'].split('|')[3]))):
                    msg=EMPTY_ED2K.removeprefix('错误：')
            # Publish the failure before acknowledging it, even while the
            # importer is busy. Never overwrite a separate indexing error.
            detail='错误：'+msg
            db.execute("UPDATE thunder_jobs SET detail=? WHERE h=?",(detail,h))
            if db.execute("UPDATE tasks SET error=? WHERE h=? AND phase='waiting' AND error=''",(detail,h)).rowcount:
                if hasattr(self.app,'note'):
                    self.app.note(db.execute('SELECT * FROM tasks WHERE h=?',(h,)).fetchone(),detail,level='error')
                if reason in ('ed2k','torrent') and row['tid']:
                    db.execute("""INSERT OR REPLACE INTO thunder_failure_observations
                        VALUES(?,?,?,'active-error','error',?,?)""",
                        (h,row['nonce'],row['tid'],received if known else None,int(time.time())))
            self.app.wake.set()
            return {}
        require(re.fullmatch(r'[0-9]{1,24}',tid))
        if p['op']=='progress':
            if row['files']:return {}
            total,received=p.get('total'),p.get('received')
            if type(total)==int and 0<total<2**50 and type(received)==int and 0<=received<=total:
                db.execute("""INSERT INTO thunder_sizes VALUES(?,?,'exact') ON CONFLICT(h) DO UPDATE
                    SET bytes=excluded.bytes,kind='exact' WHERE bytes!=excluded.bytes OR kind!='exact'""",(h,total))
                db.execute('UPDATE thunder_space SET estimate=?,received=MAX(received,?) WHERE h=? AND (estimate!=? OR received<?)',
                           (total,received,h,total,received))
            elif type(received)==int and 0<received<2**50:
                db.execute('UPDATE thunder_space SET received=? WHERE h=? AND received<?',(received,h,received))
            pct=max(0,min(100,int(p['pct'])))
            self.record_pause(p)
            if p.get('paused') is True:detail='迅雷已暂停，保留下载进度'
            elif pct==0 and not received and p.get('active') is not True:detail='迅雷已接单，等待开始下载'
            else:detail='迅雷下载中'
            if row['tid']!=tid or row['pct']!=pct or row['detail']!=detail:
                db.execute("UPDATE thunder_jobs SET tid=?,detail=?,pct=? WHERE h=?",(tid,detail,pct,h))
                if not row['tid']:self.worker_signal.set()
            return self.slow_progress(p,now)
        require(row['tid']==tid)
        if p['op']=='finish':
            db.execute('INSERT OR IGNORE INTO thunder_space(h,estimate) VALUES(?,0)',(h,))
            if db.execute('UPDATE thunder_space SET finished=? WHERE h=? AND finished=0',(time.time_ns(),h)).rowcount:
                if self.share and p.get('mediaOnly') is True and hasattr(self.app,'note'):
                    task=db.execute('SELECT * FROM tasks WHERE h=?',(h,)).fetchone()
                    self.app.note(task,'视频和所需字幕已下载，跳过未完成的非媒体附件')
                self.app.wake.set()
            turn=self.transfer_turn(h)
            if self.share and not turn and not row['files']:
                if row['detail']=='下载完成，等待 NAS 顺序写入' and row['pct']==100:return dict(turn=False)
                db.execute("UPDATE thunder_jobs SET detail='下载完成，等待 NAS 顺序写入',pct=100 WHERE h=?",(h,))
                return dict(turn=False)
            if not turn and not row['files'] and row['detail']!='下载完成，等待顺序回传':
                db.execute("UPDATE thunder_jobs SET detail='下载完成，等待顺序回传',pct=100 WHERE h=?",(h,))
            return dict(turn=turn)
        if p['op']=='plan' and not self.transfer_turn(h):return dict(wait=True)
        lease=self.leases.get(h)
        if lease and now>=lease[1]:
            self.leases.pop(h)
            self.fallback.add(h)
            lease=None
        if p.get('lease'):
            require(lease and p['lease']==lease[0])
            if p['op']=='fallback':
                self.leases.pop(h)
                self.fallback.add(h)
                self.agent_signal.set()
                if row['files'] and json.loads(row['files'])[0].get('recovery'):
                    db.execute("UPDATE thunder_jobs SET detail='错误：分卷补传失败，请核对文件、磁盘或网络后重试' WHERE h=?",(h,))
                return {}
            self.leases[h]=(lease[0],now+45)
        elif lease:
            require(p['op']=='plan')
            return dict(native=True,pct=row['pct'])
        try:
            return self.receive(p,data,row,now,received_digest)
        except OSError:
            # A real storage failure is not a network retry. Pause this claim
            # so it cannot block all other completed downloads indefinitely.
            db.execute("UPDATE thunder_jobs SET detail='错误：接收盘读写失败或已有同名文件，保留迅雷副本' WHERE h=? AND ready=0",(h,))
            self.app.wake.set()
            raise

    @staticmethod
    def init_receive(folder,direct):
        folder.mkdir(mode=0o700,parents=not direct,exist_ok=True)
        require(folder.resolve()==folder)
        if direct:
            # Keep intermediate media out of library scans, including interrupted jobs.
            sentinel=folder/'.ignore'
            if not os.path.lexists(sentinel):sentinel.touch(exist_ok=False)
            require(not sentinel.is_symlink() and sentinel.is_file() and sentinel.stat().st_size==0)

    def receive(self,p,data,row,now,received_digest,*,local=False):
        h=row['h']
        db=self.app.db
        folder=self.folder(h)
        direct=bool(self.direct(h))
        disk=folder.parent if direct else self.app.ssd
        reserve=int(self.env.get('RESERVE_GIB','10') if direct else self.env.get('SSD_RESERVE_GIB','20'))*2**30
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
                require(ed2k_name(name,orig,h) or (orig=='.'+name and re.fullmatch(r'[a-z]{2,12}-\d{2,6}[_-]4k\.(?:mp4|ass|ssa|srt|vtt|idx|sub)',name,re.I)))
                clean.append(dict(name=name,size=size,progress=1,original=orig))
            require(videos==1 or (direct and videos==len(clean) and series(clean)))
            src=db.execute('SELECT uri FROM thunder_source WHERE h=?',(h,)).fetchone()
            if src and src[0]:
                from urllib.parse import unquote
                require(len(clean)==1 and clean[0]['size']==int(src[0].split('|')[3]))
                require(clean[0]['name']==unquote(src[0].split('|')[2]))
                require(ed2k_name(clean[0]['name'],clean[0]['original'],h))
            else:require(all(f['original'] in (f['name'],'.'+f['name']) for f in clean))
            if p.get('mainOnly') is True:
                require(len(clean)==1 and not (src and src[0]))
                clean[0]['mainOnly']=True
            if p.get('mediaOnly') is True:
                require(self.share and not (src and src[0]))
                clean[0]['mediaOnly']=True
            if any('companions' in f for f in files):
                require(self.share and clean[0].get('mainOnly') and clean[0]['original']==clean[0]['name'])
                main=clean[0]
                base=Path(main['name']).stem.lower()
                require(main['size']>=2**30 and re.fullmatch(r'[a-z]{2,12}-[0-9]{2,9}',base)
                        and main['name'].lower()==base+'.mp4')
                clips=files[0]['companions']
                require(isinstance(clips,list) and len(clips)==2)
                for clip in clips:
                    require(isinstance(clip,dict) and set(clip)=={'name','size'} and isinstance(clip['name'],str)
                            and type(clip['size'])==int and 0<clip['size']<=96*2**20 and clip['size']*32<main['size'])
                require({f['name'].lower() for f in clips}=={base+'-food.mp4',base+'-hd.mp4'})
                main['companions']=clips
            raw=json.dumps(clean,sort_keys=True)
            require(not row['files'] or raw==row['files'])
            if not row['files']:
                require(not folder.exists())
                if shutil.disk_usage(disk).free<=sum(f['size'] for f in clean)+reserve:
                    db.execute("UPDATE thunder_jobs SET detail='错误：接收盘可用空间不足，已保留迅雷副本' WHERE h=?",(h,))
                    raise ValueError('space')
                msg='迅雷顺序写入目标盘' if direct else '迅雷回传至 NAS SSD'
                if self.share:msg='NAS 正在从共享 SSD 顺序写入'
                db.execute('UPDATE thunder_jobs SET files=?,detail=?,pct=0 WHERE h=?',(raw,msg,h))
            self.init_receive(folder,direct)
            if self.share:
                if not row['files']:
                    db.execute('UPDATE thunder_space SET received=MAX(received,?) WHERE h=?',
                               (sum(f['size'] for f in clean),h))
                self.app.wake.set()
                return dict(native=True,pct=row['pct'])
            if (p.get('native') is True and self.worker_seen is not None and now-self.worker_seen<8
                    and h not in self.fallback and self.offer in (None,h)):
                self.offer=h
                self.worker_signal.set()
                return dict(native=True,pct=row['pct'])
            if self.offer==h:self.offer=None
            return {}
        files=json.loads(row['files'])
        require(p['op'] in ('next','chunk') and bool(data)==(p['op']=='chunk'))
        # Legacy agents and fallback range reads retain their 4 MiB limit.
        limit=BATCH if p.get('batch') is True else MAX
        total=sum(f['size'] for f in files)
        pos=0
        for i,f in enumerate(files):
            dest=folder/f['name']
            require(not dest.is_symlink())
            if dest.exists():
                self.verify_part(h,dest,i)
                require(dest.stat().st_size==f['size'])
                pos+=f['size']
                continue
            temp=folder/('.part-'+str(i))
            require(not temp.is_symlink())
            prior=self.verify_part(h,temp,i)
            offset=temp.stat().st_size if temp.exists() else 0
            require(offset<=f['size'])
            if data:
                require(p['op']=='chunk' and i==p['index'] and offset==p['offset'])
                require(len(data)==min(limit,f['size']-offset))
                if not local:require((received_digest or hashlib.sha256(data).hexdigest())==p['digest'])
                if shutil.disk_usage(folder).free<=len(data)+reserve:
                    db.execute("UPDATE thunder_jobs SET detail='错误：接收盘空间不足，已暂停写入' WHERE h=?",(h,))
                    raise ValueError('space')
                def safe_open(path,flags):
                    return os.open(path,flags|getattr(os,'O_NOFOLLOW',0),0o600)
                with open(temp,'ab' if prior else 'xb',opener=safe_open) as w:
                    st=os.fstat(w.fileno())
                    require(st.st_size==offset and os.path.samestat(st,temp.lstat()))
                    require(self.stat_signature(st)==prior if prior else st.st_nlink==1)
                    if local and not prior:
                        # Pin the new inode before writing the first byte.
                        db.execute('INSERT INTO thunder_parts VALUES(?,?,?)',(h,i,self.stat_signature(st)))
                    require(w.write(data)==len(data))
                    w.flush()
                    os.fsync(w.fileno())
                    st=os.fstat(w.fileno())
                    require(st.st_size==offset+len(data))
                # Windows may finalize timestamps only after the handle closes.
                final=temp.lstat()
                require(os.path.samestat(st,final) and st.st_size==final.st_size)
                sig=self.stat_signature(final)
                if os.name!='nt':require(sig==self.stat_signature(st))
                db.execute('INSERT OR REPLACE INTO thunder_parts VALUES(?,?,?)',(h,i,sig))
                offset+=len(data)
                data=None
                pct=(pos+offset)*100//total
                if pct!=row['pct']:db.execute('UPDATE thunder_jobs SET pct=? WHERE h=?',(pct,h))
            if offset<f['size']:
                response=dict(index=i,offset=offset,size=min(MAX,f['size']-offset))
                if limit==BATCH:
                    response.update(batchSize=min(BATCH,f['size']-offset),window=3)
                return response
            exchange(temp,dest,1)
            self.verify_part(h,dest,i)
            pos+=offset
        require(not data)
        if direct:
            marker=folder/'.ignore'
            if marker.exists():
                require(not marker.is_symlink() and marker.is_file() and marker.stat().st_size==0)
                marker.unlink()
        if hasattr(os,'O_DIRECTORY'):
            fd=os.open(folder,os.O_DIRECTORY)
            try:os.fsync(fd)
            finally:os.close(fd)
        if local:self.local_sources(h,files)
        db.execute("UPDATE thunder_jobs SET ready=1,detail=?,pct=100 WHERE h=?",
                   ('NAS 本地顺序写入完成' if local else '迅雷回传已完成',h))
        self.app.wake.set()
        self.leases.pop(h,None)
        self.fallback.discard(h)
        self.agent_signal.set()
        return dict(done=True)

    def wait_for_previous(self,p):
        # Only the next two batches of the same file may arrive early. Re-read
        # state after waking; dispatch verifies the original claim and file identity.
        if p.get('window') not in (2,3) or not p.get('offset'):return
        require(p.get('batch') is True and type(p['offset'])==int and type(p['index'])==int)
        row=self.row(p['h'])
        require(row and row['nonce']==p['nonce'] and not row['ready'] and row['tid']==p['tid'])
        files=json.loads(row['files'])
        require(0<=p['index']<len(files) and 0<p['offset']<files[p['index']]['size'])
        part=self.folder(p['h'])/('.part-'+str(p['index']))
        def position():
            return part.lstat().st_size if part.exists() else 0
        if p['offset']-position() in range(BATCH,p['window']*BATCH,BATCH):
            require(self.committed.wait_for(lambda:position()==p['offset'],timeout=10))

    def handle(self,api):
        status=400
        guarded=False
        out={}
        try:
            n=int(api.headers.get('Content-Length',0))
            require(0<n<=BATCH+32768)
            header=api.rfile.readline(min(n,32768))
            require(header.endswith(b'\n'))
            p=json.loads(header)
            require(isinstance(p,dict))
            require(len(self.key)==64 and hmac.compare_digest(self.key,p.pop('key','')))
            if self.share:require(n==len(header))
            limit=BATCH if p.get('op')=='chunk' and p.get('batch') is True else MAX
            require(n-len(header)<=limit)
            if n>MAX or p.get('op')=='chunk':
                guarded=self.inflight.acquire(timeout=1)
                require(guarded)
            # Hash as bytes arrive; do not touch the disk until the full
            # authenticated request and its checksum have been validated.
            data=bytearray(n-len(header))
            view=memoryview(data)
            digest=hashlib.sha256()
            while view:
                count=api.rfile.readinto(view[:262144])
                require(count)
                digest.update(view[:count])
                view=view[count:]
            with self.committed:
                if p.get('op')=='chunk':
                    self.wait_for_previous(p)
                    if not self.writer.acquire(timeout=1):raise ValueError('writer busy')
                    try:out=self.dispatch(p,data,received_digest=digest.hexdigest())
                    finally:self.writer.release()
                    self.committed.notify_all()
                else:out=self.dispatch(p,data)
            # Wait outside the transfer lock. Notifications persist across
            # the gap between the first dispatch and entering wait().
            if p.get('wait') is True and p.get('many') is True and p['op'] in ('poll','worker'):
                worker=p['op']=='worker'
                if not out.get('h') and not out.get('jobs'):
                    signal=self.worker_signal if worker else self.agent_signal
                    # New jobs, disk holds, transfer completion and cleanup all
                    # wake their consumer. Stay below the 8s native worker TTL.
                    signal.wait(5)
                    signal.clear()
                    with self.committed:out=self.dispatch(p,data)
                out['waited']=True
            status=200
        except (ValueError,KeyError,TypeError,IndexError,OSError,AttributeError):pass
        finally:
            if guarded:self.inflight.release()
        body=json.dumps(out).encode()
        # Keep only successful transfer connections alive. Other endpoints
        # retain their original close semantics, as do malformed requests.
        reuse=(status==200 and p.get('op')=='chunk' and api.request_version=='HTTP/1.1'
               and api.headers.get('Connection','').lower()!='close' and not out.get('done'))
        if reuse:
            api.protocol_version='HTTP/1.1'
            api.close_connection=False
        api.send_response(status)
        api.send_header('Content-Type','application/json')
        api.send_header('Content-Length',str(len(body)))
        api.end_headers()
        api.wfile.write(body)
        if reuse:del api.protocol_version
