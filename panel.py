"""Single-port settings API. The startup state root anchors the private overrides."""
import time, os, json, re, tempfile, ipaddress, sqlite3, fcntl, secrets
from pathlib import Path
from urllib.parse import urlsplit

fields="BIND PORT TOKEN PANEL_KEY EMBY EMBY_KEY EMBY_LIBRARY EMBY_FOLDER_ID JAVDB_COOKIE PROBE_HOURS CACHE_DAYS STATE SSD SCRATCH LIBRARY WATCH_DIR WATCH_NORMAL_DIR WATCH_INTERVAL WATCH_STABLE WATCH_LTX LTX_REPLACE MAX_DOWNLOADS POLL SSD_RESERVE_GIB RESERVE_GIB ALLOW_SHARED_DEVICE".split()
hidden=set("TOKEN PANEL_KEY EMBY_KEY JAVDB_COOKIE".split())
limits=dict(PROBE_HOURS=(1,168),CACHE_DAYS=(0,365),WATCH_INTERVAL=(10,86400),WATCH_STABLE=(10,86400),PORT=(1024,65535),MAX_DOWNLOADS=(1,32),POLL=(2,3600),SSD_RESERVE_GIB=(0,1000000),RESERVE_GIB=(0,1000000))
defaults=dict(WATCH_LTX="no",LTX_REPLACE="no",PROBE_HOURS="6",CACHE_DAYS="30",WATCH_INTERVAL="60",WATCH_STABLE="120",BIND="127.0.0.1",PORT="8765",MAX_DOWNLOADS="1",POLL="15",SSD_RESERVE_GIB="20",RESERVE_GIB="10",ALLOW_SHARED_DEVICE="no")
paths=set("SSD SCRATCH LIBRARY STATE EMBY_LIBRARY".split())
slow_fields={'SLOW_REQUEUE','AUTO_PAUSE','SLOW_MINUTES','SLOW_KIB','HIGH_PROGRESS_PCT','HIGH_PROGRESS_MINUTES'}
fields.extend(sorted(slow_fields))
limits.update(HIGH_PROGRESS_PCT=(1,99),HIGH_PROGRESS_MINUTES=(1,10080),SLOW_MINUTES=(1,1440),SLOW_KIB=(1,1048576))
defaults.update(HIGH_PROGRESS_PCT='90',HIGH_PROGRESS_MINUTES='30',SLOW_REQUEUE='no',AUTO_PAUSE='no',SLOW_MINUTES='10',SLOW_KIB='200')

def load(env):
    path=Path(env["STATE"]).resolve(strict=True)/"panel.json"
    if path.exists():
        if path.is_symlink() or path.stat().st_mode & 0o077:
            raise RuntimeError("Unsafe settings permissions")
        values=json.loads(path.read_text())
        values.pop('STAGE',None)  # legacy path; old backups are never removed
        for obsolete in 'QB QB_USER QB_PASSWORD QB_LOCAL THUNDER_FIRST QB_SSD REMOVE_QB_AFTER_IMPORT SLOW_NEW_SLOTS'.split():
            values.pop(obsolete,None)
        if not set(values)<=set(fields): raise RuntimeError('Invalid settings keys')
        env.update(values)
    return path

def cookie_header(value):
    """Accept Cookie and a single Set-Cookie; never send response attributes."""
    if not isinstance(value,str) or not value.strip() or len(value)>16384 or not value.isascii():
        raise ValueError('请填写完整 Cookie，例如 name=value; name2=value2')
    if re.search(r'[\x00-\x1f\x7f]',value):raise ValueError('Cookie 不能包含换行或控制字符')
    value=re.sub(r'^\s*(?:set-cookie|cookie)\s*:\s*','',value,flags=re.I)
    result={}
    for entry in value.strip().rstrip(';').split(';'):
        name,sep,v=entry.strip().partition('=')
        if name.lower() in ('secure','httponly','partitioned') and not sep:continue
        if name.lower() in ('path','domain','expires','max-age','samesite','priority') and sep:continue
        if not sep or not re.fullmatch(r"[!#$%&'*+\-.^_~a-zA-Z0-9|]+",name):
            raise ValueError('格式错误：每项应为名称=值，各项用英文分号分隔')
        if re.search(r'[\s,\\]',v) or name in result:raise ValueError('Cookie 包含空格、重复名称或无效分隔符')
        result[name]=v
    if not any(result.values()):raise ValueError('未找到有效的 Cookie 键值对')
    return '; '.join(k+'='+v for k,v in result.items())

def current(env):
    return {k:env.get(k,defaults.get(k,'')) for k in fields}

def audit(app,detail):
    import time
    app.db.execute('INSERT INTO config_log(stamp,detail) VALUES(?,?)',(int(time.time()),detail))
    app.db.execute('DELETE FROM config_log WHERE id<=(SELECT max(id)-500 FROM config_log)')

def audit_delta(app,before,delta):
    visible=set(limits)|{'WATCH_LTX','LTX_REPLACE','ALLOW_SHARED_DEVICE','SLOW_REQUEUE','AUTO_PAUSE'}
    parts=[]
    for key,value in sorted(delta.items()):
        if key in visible:parts.append(f'{key}: {before[key]} → {value}')
        else:parts.append(key+(' 已更新（隐藏内容）' if value else ' 已清除'))
    audit(app,'面板保存成功 · '+'；'.join(parts))

TERMINAL = ('done', 'cancelled', 'skipped')
QUEUE_ORDER = """ ORDER BY CASE WHEN tasks.h=? THEN 0
        WHEN phase IN ('done','cancelled','skipped') THEN 4
        WHEN error!='' THEN 1 WHEN phase IN ('indexing','notify','cleanup','waiting') THEN 2 ELSE 3 END,
        CASE WHEN phase='queued' AND y.state='moved' THEN 1 ELSE 0 END,
        CASE WHEN phase='queued' AND y.state='moved' THEN y.id
             WHEN phase NOT IN ('done','cancelled','skipped') THEN tasks.rowid ELSE -tasks.rowid END,coalesce(y.id,0)
"""
def origin(value):
    if not isinstance(value,str) or len(value)>2048:return ''
    url=value.split('?',1)[0].split('#',1)[0].rstrip('/')
    return url if re.fullmatch(r'https://(?:javdb\.com/v/[A-Za-z0-9_-]{1,80}|ltxlib\.dpdns\.org/movie/[A-Za-z0-9_~-]{1,100})',url) else ''

def task_context(db,task):
    h=task['h']
    row=db.execute('SELECT url FROM task_origins WHERE h=?',(h,)).fetchone()
    if row and origin(row[0]):task['origin']=origin(row[0])
    size=db.execute("""SELECT z.bytes,z.kind,b.estimate,s.uri!='',b.received FROM thunder_space b
        LEFT JOIN thunder_sizes z USING(h) LEFT JOIN thunder_source s USING(h) WHERE b.h=?""",(h,)).fetchone()
    if size:
        n,kind,estimate,ed,received=size
        if not n and (ed or estimate!=8*2**30):n,kind=estimate,('exact' if ed else 'estimate')
        if n:task.update(sizeBytes=n,sizeKind=kind)
        task['resourceKind']='ED2K' if ed else '磁力'
        task['receivedBytes']=received
    elif task.get('mode')=='inbox':
        entry=db.execute('SELECT identity FROM imports WHERE h=?',(h,)).fetchone()
        bits=entry[0].split(':') if entry and entry[0] else []
        if len(bits)==5 and bits[2].isdigit():task.update(sizeBytes=int(bits[2]),sizeKind='exact')
    if task['error'] or task['phase']=='waiting':
        obs=db.execute("""SELECT f.status,f.received,f.observed FROM thunder_failure_observations f
            JOIN thunder_jobs j USING(h,nonce,tid) WHERE j.h=?""",(h,)).fetchone()
        if obs:
            task['native']=dict(status=obs[0],received=obs[1],at=obs[2],stale=time.time()-obs[2]>900)

def queue_overview(app, page=None):
    """Paired client read only; summary contains counts, never task identifiers."""
    groups=app.db.execute("""SELECT phase,count(*) AS n,sum(CASE WHEN error!='' THEN 1 ELSE 0 END) AS errors
        FROM tasks GROUP BY phase""").fetchall()
    phases={r[0]:r[1] for r in groups}
    attention=sum(r[2] for r in groups if r[0] not in TERMINAL)
    historic=sum(r[2] for r in groups if r[0] in TERMINAL)
    with_bytes=app.db.execute("""SELECT count(*) FROM tasks JOIN thunder_space USING(h)
        WHERE phase NOT IN ('done','cancelled','skipped') AND received>0""").fetchone()[0]
    result=dict(schema=1,scope='bridge_all',total=sum(phases.values()),phases=phases,
                activeErrors=attention,terminalWithError=historic,activeWithBytes=with_bytes,
                workerOnline=bool(app.thunder.online()))
    if page is not None:
        if type(page) is not int or page<0:raise ValueError('invalid queue page')
        page=min(page,max(0,(result['total']-1)//20))
        rows=app.db.execute("""SELECT tasks.h,code,src,phase,error FROM tasks
            LEFT JOIN thunder_yields y ON y.h=tasks.h """+QUEUE_ORDER+
            " LIMIT 20 OFFSET ?",(getattr(app,'running_h',None),20*page))
        result.update(page=page,rows=[dict(row) for row in rows])
    return result

def live(app,env,h=None,page=0,search='',*,opened=None,show_all=False,only_empty=False):
    import time
    if opened is not None:
        if not isinstance(opened,list) or len(opened)>20 or any(not isinstance(x,str) or not 0<len(x)<=64 for x in opened):
            raise ValueError('无效的日志任务列表')
        opened=set(opened)
    def logs(task_id):
        sql='SELECT substr(h,1,12) AS ref,code,stamp,level,detail FROM events '+('WHERE h=? ' if task_id else '')+'ORDER BY id DESC LIMIT 100'
        return [dict(x) for x in app.db.execute(sql,(task_id,) if task_id else ())]
    page=max(0,int(page))
    term=str(search).strip().upper()[:64]
    running=getattr(app,'running_h',None)
    pending=app.thunder.empty_downloads(app.db) if hasattr(app,'thunder') else {}
    condition='instr(code,?)>0'
    params=[term]
    if only_empty:
        condition+=' AND tasks.h IN (SELECT value FROM json_each(?))'
        params.append(json.dumps(list(pending)))
    total=app.db.execute('SELECT count(*) FROM tasks WHERE '+condition,params).fetchone()[0]
    page=min(page,max(0,(total-1)//20))
    query="""SELECT tasks.h,code,mode,src,phase,error,due,reason,created,estimated AS createdEstimated,
        CASE WHEN y.confirmed=1 THEN 'residue' ELSE y.state END AS rotation,p.state AS pauseState,
        coalesce(y.moves,0) AS moves,
        (SELECT tid FROM thunder_jobs j WHERE j.h=tasks.h) AS workerTid
        FROM tasks LEFT JOIN deferred USING(h) LEFT JOIN task_times USING(h)
        LEFT JOIN thunder_yields y ON y.h=tasks.h LEFT JOIN thunder_pauses p ON p.h=tasks.h
        WHERE """+condition+""" """+QUEUE_ORDER+"""        LIMIT 20 OFFSET ?"""
    disks,sizes=app.storage()
    tasks=[]
    policy=app.thunder.slow_policy() if hasattr(app,'thunder') else None
    for row in app.db.execute(query,(*params,running,20*page)):
        task=dict(row)
        task_context(app.db,task)
        if task['h'] in pending:task['emptyId']=pending[task['h']]
        if task['phase'] not in ('queued','waiting'):task.pop('moves')
        else:
            recorded=app.db.execute('SELECT received FROM thunder_space WHERE h=?',(task['h'],)).fetchone()
            if recorded and recorded[0]>0:task['preserveProgress']=True
            elif task['phase']=='queued' and policy and policy[3] and not task['error']:
                task['slowMinutes']=policy[0]//60
        if task['phase']=='waiting' and not task['error']:
            sample=app.thunder.samples.get(task['h'])
            if sample and sample['rate'] is not None and time.monotonic()-sample['seen']<=25:
                task['speedKiB']=round(sample['rate']/1024,1)
                if sample['last']>0:task['preserveProgress']=True
                elif (not task.get('preserveProgress') and policy and policy[3] and policy==sample['identity'][2] and not task['pauseState']
                        and task['rotation'] not in ('kept','issued','residue')):
                    task['slowMinutes']=policy[0]//60
                if sample['rate']<policy[1]:
                    task['slowSeconds']=int(sample['at']-sample['start'])
        task['createdEstimated']=bool(task['createdEstimated'])
        if opened and task['h'] in opened:task['events']=logs(task['h'])
        if task['error'].startswith('错误：迅雷报告 ED2K 下载失败') and hasattr(app,'thunder'):
            old=app.thunder.failed_ed2k(app.db,task['h'])
            if old:task['failedEd2kId']=old[0]
        if task['h'] in sizes:task['partial']=sizes[task['h']]
        if task['mode']=='inbox' or task['src']=='LTX':
            sub=app.db.execute("SELECT detail FROM events WHERE h=? AND detail LIKE '%字幕%' ORDER BY id DESC LIMIT 2",(task['h'],)).fetchall()
            if sub:task['subs']=' · '.join(x[0] for x in sub)
        if task['phase']=='skipped' and task['mode']=='inbox':task['normalOnly']=app.normal_inbox(task['h'])
        if task['phase'] not in ('done','skipped','cancelled') and not task['error']:
            task['progress']=app.progress.get(task['h'])
            if task['phase']=='waiting' and app.thunder.online():
                # The worker may still be copying another video. Do not show
                # stale percentages or overwrite a live scraper stage.
                job=app.db.execute('SELECT detail,pct,ready FROM thunder_jobs WHERE h=?',(task['h'],)).fetchone()
                previous=task['progress'] or {}
                if job and job[2] and previous.get('detail','') in ('','迅雷下载中','NAS 正在从共享 SSD 顺序写入','下载完成，等待 NAS 顺序写入'):
                    task['progress']=dict(detail='写入完成，等待刮削入库',pct=100,level='info',extra='',since=None)
                elif job and not job[2] and job[0] and not job[0].startswith('错误'):
                    native=task.get('native',{})
                    label=job[0]
                    if label=='迅雷下载中' and not native.get('stale') and not task.get('speedKiB'):
                        label={'wait':'迅雷等待中','pause':'迅雷已暂停','error':'迅雷报告失败，等待核对','missing':'迅雷未找到任务'}.get(native.get('status'),label)
                    task['progress']=dict(detail=label,pct=job[1],level='info',extra='',
                        since=previous.get('since') if previous.get('detail')==job[0] else None)
        tasks.append(task)
    audit=getattr(getattr(app,'thunder',None),'failure_summary',None)
    failures=[dict(r) for r in app.db.execute("""SELECT t.code,f.tid,f.observed,
        CASE WHEN j.tid IS NULL THEN 'old' WHEN t.phase IN ('cancelled','skipped','done') THEN 'history' ELSE 'current' END AS kind
        FROM thunder_failure_observations f LEFT JOIN tasks t USING(h)
        LEFT JOIN thunder_jobs j ON j.h=f.h AND j.nonce=f.nonce AND j.tid=f.tid
        WHERE f.status='error' AND f.observed>=? AND (j.tid IS NULL OR t.error!='' OR (t.phase='waiting' AND f.scope='active'))
        ORDER BY f.observed DESC LIMIT 100""",(int(time.time())-900,))] if audit else []
    removals=[dict(r) for r in app.db.execute("""SELECT code,tid,state FROM thunder_deletions
        WHERE state NOT IN ('deleted','missing') OR stamp>=? ORDER BY stamp DESC LIMIT 50""",(int(time.time())-600,))] if audit else []
    return dict(deletions=removals,nativeErrors=failures,failureAudit=audit(app.db) if audit else None,tasks=tasks,page=page,emptyCount=len(pending),total=total,running=running,disks=disks,events=logs(h) if opened is None or show_all else [],
                now=int(time.time()),watch=app.watch_info if env.get('WATCH_DIR') or env.get('WATCH_NORMAL_DIR') else '未启用')

def view(app,env):
    data=current(env)
    target=Path(data['EMBY_LIBRARY'])
    mismatch=target.is_dir() and target.resolve()!=app.lib and not target.samefile(app.lib)
    metrics=dict(status=app.session_state,checked=app.last_check,hits=app.cache_hits,last=app.last_scrape,
        waiting=app.db.execute("SELECT count(*) FROM tasks WHERE phase='deferred' AND error=''").fetchone()[0])
    import time
    seen=getattr(getattr(app,'thunder',None),'slow_client',None)
    controller=getattr(getattr(app,'thunder',None),'control_seen',None)
    return dict(switchAgent=getattr(getattr(app,'thunder',None),'switch_agent_online',lambda:False)(),
                pauseController=controller is not None and time.monotonic()-controller<30,slowAgent=seen is not None and time.monotonic()-seen<30,
                thunderOnline=hasattr(app,'thunder') and app.thunder.online(),scrape=metrics,pathWarning='Emby 入库目录与实际输出位置不一致，请核对两个目录是否指向同一处。' if mismatch else getattr(app,'library_warning',''),watch=app.watch_info if data['WATCH_DIR'] or data['WATCH_NORMAL_DIR'] else '未启用',values={k:v for k,v in data.items() if k not in hidden},
                configured=[k for k in hidden if data[k]],revision=app.revision,
                tasks=live(app,env,opened=[])['tasks'])

def validate(c,changes,Stop):
    for k,(lo,hi) in limits.items():
        if not c[k].isascii() or not c[k].isdigit() or not lo<=int(c[k])<=hi:
            raise Stop(f'{k} 必须在 {lo} 到 {hi} 之间')
    for k in ('WATCH_LTX','LTX_REPLACE','ALLOW_SHARED_DEVICE','SLOW_REQUEUE','AUTO_PAUSE'):
        if c[k] not in ('yes','no'):raise Stop(k+' 开关无效')
    try:ip=ipaddress.IPv4Address(c['BIND'])
    except ValueError:raise Stop('监听地址应为本机 IPv4')
    if not (ip.is_private and not ip.is_unspecified) and 'BIND' in changes:
        raise Stop('仅支持本机回环或内网地址')
    for k in paths|{k for k in ('WATCH_DIR','WATCH_NORMAL_DIR') if c[k]}:
        if not c[k].startswith('/') or '..' in Path(c[k]).parts or c[k].strip('/')=='':
            raise Stop(k+' 需要专用绝对路径')
    for k,secret in [('EMBY','EMBY_KEY')]:
        u=urlsplit(c[k])
        if u.scheme not in ('http','https') or not u.hostname or u.username or u.query or u.fragment:
            raise Stop(k+' URL 无效')
        try:
            if u.port==0 or u.netloc.endswith(':'):raise ValueError
        except ValueError:raise Stop(k+' 端口无效')
        if k in changes and secret not in changes and c[secret]:
            raise Stop('修改服务地址须重新输入对应密钥或密码')
    if not c['EMBY_KEY'] or (c['EMBY_FOLDER_ID'] and not c['EMBY_FOLDER_ID'].isascii()) or not re.fullmatch('[0-9]*',c['EMBY_FOLDER_ID']):
        raise Stop('Emby 密钥或目录 ID 无效')
    if not re.fullmatch(r'[a-zA-Z0-9_-]{32,256}',c['TOKEN']):raise Stop('API 令牌需要 32–256 位字母、数字、下划线或短横线')
    if len(c['PANEL_KEY'])<12 or c['PANEL_KEY'] in (c['TOKEN'],c['EMBY_KEY']): raise Stop('面板密码至少 12 位且不得与 API 令牌相同')

def persist(app,candidate):
    with tempfile.NamedTemporaryFile('w',dir=app.settings.parent,delete=False) as out:
        try:
            os.fchmod(out.fileno(),0o600)
            json.dump(candidate,out)
            out.flush()
            os.fsync(out.fileno())
            os.replace(out.name,app.settings)
        finally:Path(out.name).unlink(missing_ok=True)

def update(server,p,env,Stop):
    with server.app.config_lock:
        return update_locked(server,p,env,Stop)

def update_locked(server,p,env,Stop):
    app=server.app
    if p.get('revision')!=app.revision:raise Stop('配置已更新，请刷新后重试')
    before=current(env)
    changes=p.get('changes')
    if not isinstance(changes,dict) or not set(changes)<=set(fields):raise Stop('未知字段')
    if any(not isinstance(v,str) or re.search(r'[\x00-\x1f]',v) for v in changes.values()):raise Stop('非法内容')
    if changes.get('JAVDB_COOKIE'):
        try:changes=dict(changes,JAVDB_COOKIE=cookie_header(changes['JAVDB_COOKIE']))
        except ValueError as exc:raise Stop(str(exc)) from exc
    delta={k:v for k,v in changes.items() if v!=before[k]}
    if not delta:return view(app,env)
    candidate=before|delta
    validate(candidate,{k:v for k,v in changes.items() if k in delta or k in hidden},Stop)
    if not app.apply_lock.acquire(False):
        if not set(delta)<=({'POLL','MAX_DOWNLOADS','WATCH_INTERVAL','WATCH_STABLE'}|slow_fields):
            raise Stop('正在处理文件，请稍后保存')
        persist(app,candidate)
        env.update(delta)
        app.revision=secrets.token_hex(16)
        audit_delta(app,before,delta)
        app.wake.set()
        return view(app,env)
    newserver=db=lock=None
    try:
        if (paths|{'EMBY','EMBY_FOLDER_ID'}) & delta.keys():
            if app.db.execute("SELECT 1 FROM tasks WHERE phase NOT IN ('done','cancelled','skipped') LIMIT 1").fetchone():
                raise Stop('请先完成或取消未结束任务，再变更存储、地址或清理策略')
        if {'WATCH_DIR','WATCH_NORMAL_DIR'} & delta.keys() and app.db.execute("SELECT 1 FROM tasks WHERE mode='inbox' AND phase NOT IN ('done','cancelled','skipped') LIMIT 1").fetchone():
            raise Stop('请先完成或取消未结束的目录导入任务')
        dirs=app.check_paths(candidate)
        if any(not os.access(x,os.W_OK|os.X_OK) for x in dirs):raise Stop('目录没有写入权限')
        if 'STATE' in delta and dirs[0]!=app.state:
            if any(dirs[0].iterdir()) or dirs[0].stat().st_mode&0o077:raise Stop('新状态目录必须为空，权限 700')
            lock=(dirs[0]/'writer.lock').open('x')
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            db=sqlite3.connect(dirs[0]/'tasks.db',check_same_thread=False,isolation_level=None)
            db.row_factory=sqlite3.Row
            app.db.backup(db)
        if {'PORT','BIND'} & delta.keys():
            try:newserver=type(server)((candidate['BIND'],int(candidate['PORT'])),server.RequestHandlerClass)
            except OSError:raise Stop('监听地址不可用或端口被占用，未保存')
        persist(app,candidate)
        env.update(candidate)
        app.state,app.ssd,app.lib,app.tmp=dirs
        if db:
            app.db.close();app.lock.close()
            app.db,app.lock=db,lock
            db=lock=None
        app.e.cookies.clear()
        app.e.headers['X-Emby-Token']=candidate['EMBY_KEY']
        app.storage_due=0
        app.catalog_until=0
        app.check_after=0
        if delta.get('WATCH_LTX')=='yes':app.recheck(as_ltx=True)
        elif delta.get('LTX_REPLACE')=='yes':app.recheck(as_ltx=candidate['WATCH_LTX']=='yes')
        if 'JAVDB_COOKIE' in delta:
            app.db.execute('UPDATE deferred SET due=0,attempt=0')
            app.session_state='即将检测'
            app.last_check=0
        if {'JAVDB_COOKIE','PROBE_HOURS'} & delta.keys():app.next_probe=0
        if 'CACHE_DAYS' in delta:app.next_prune=0
        if {'WATCH_DIR','WATCH_NORMAL_DIR','WATCH_LTX','WATCH_INTERVAL','WATCH_STABLE'} & delta.keys():
            app.observed={}
            app.next_scan=0
            app.watch_info='等待检查'
        if newserver:
            newserver.app=app
            server.next_listener=newserver
            newserver=None
        app.revision=secrets.token_hex(16)
        audit_delta(app,before,delta)
        app.wake.set()
        return view(app,env)
    finally:
        if newserver:newserver.server_close()
        if db:
            db.close()
            (dirs[0]/'tasks.db').unlink(missing_ok=True)
        if lock:
            lock.close()
            (dirs[0]/'writer.lock').unlink(missing_ok=True)
        app.apply_lock.release()
