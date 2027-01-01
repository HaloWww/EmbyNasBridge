from pathlib import Path
import sqlite3,tempfile,hashlib
from types import SimpleNamespace
from thunder import Thunder,MAX
def reject(fn):
    try:fn()
    except ValueError:return
    raise AssertionError
with tempfile.TemporaryDirectory() as d:
    root=Path(d).resolve()
    (root/'thunder.key').write_text('k'*64)
    app=SimpleNamespace(db=sqlite3.connect(':memory:'),state=root,ssd=root,wake=SimpleNamespace(set=lambda:None))
    app.db.row_factory=sqlite3.Row
    app.db.execute('create table tasks(h text,phase text,error text)')
    env={'SSD_RESERVE_GIB':'0'}
    t=Thunder(app,env)
    h='c'*40
    t.assign(h)
    assert t.row(h) and not t.online()
    block=bytes(MAX)
    assert t.dispatch(dict(op='verify',digest=hashlib.sha256(block).hexdigest()),block)['verified']
    assert not t.online(), 'diagnostic request must not impersonate desktop agent'
    reject(lambda:t.dispatch(dict(op='verify',digest='bad'),block))
    assert not t.online()
    assert not t.dispatch(dict(op='poll'),None)
    app.db.execute("insert into tasks values(?,'waiting','')",(h,))
    p=t.dispatch(dict(op='poll'),None)
    p.update(tid='123',op='progress',pct=23)
    t.dispatch(p,None)
    notes=[]
    app.note=lambda task,msg,pct=None,extra='',level='info':notes.append((msg,pct,extra))
    t.last=None
    assert t.download({'h':h},t.row(h),ValueError) is None
    assert notes[-1][1] is None and '23%' in notes[-1][2] and 'NAS Agent' in notes[-1][0]
    resumed=t.dispatch(dict(op='poll'),None)
    assert resumed['tid']=='123' and resumed['nonce']==p['nonce']
    t.download({'h':h},t.row(h),ValueError)
    assert notes[-1][1:]==(23,'')
    reject(lambda:t.dispatch(dict(p,tid='444'),None))
    bad=lambda name:dict(p,op='plan',files=[dict(name=name,size=11)])
    reject(lambda:t.dispatch(bad('../abc.mp4'),None))
    reject(lambda:t.dispatch(bad('x.exe'),None))
    p.update(op='plan',files=[dict(name='one.mp4',size=MAX+4),dict(name='one.srt',size=3)])
    t.dispatch(p,None)
    def push(index,off,data):
        return t.dispatch(dict(p,op='chunk',index=index,offset=off,digest=hashlib.sha256(data).hexdigest()),data)
    blob=b'a'*MAX
    assert push(0,0,blob)['offset']==MAX
    t=Thunder(app,env)
    assert t.dispatch(dict(p,op='next'),None)['offset']==MAX
    reject(lambda:push(0,0,blob))
    assert push(0,MAX,b'end!')['index']==1
    assert push(1,0,b'sub')['done']
    assert (t.folder(h)/'one.mp4').read_bytes()==blob+b'end!'
    assert not t.dispatch(dict(op='poll'),None)
    print('Thunder tests passed')

    # New tasks pin the destination, even after restart. Old jobs remain on SSD.
    target=root/'target'
    target.mkdir()
    env['RESERVE_GIB']='0'
    h='e'*40
    t.assign(h)
    t.prepare(h,target)
    app.db.execute("insert into tasks values(?,'waiting','')",(h,))
    p=t.dispatch(dict(op='poll'),None)
    p.update(tid='987',op='progress',pct=100)
    t.dispatch(p,None)
    p.update(op='plan',native=True,mainOnly=True,files=[dict(name='one.mp4',size=MAX+4)])
    assert not t.dispatch({'op':'worker'},None)
    assert t.dispatch(p,None)['native']
    worker=t.dispatch({'op':'worker'},None)
    assert worker['h']==h and worker['files'][0]['mainOnly']
    assert not t.dispatch(dict(op='poll',many=True),None)['jobs'], 'do not recheck Thunder during a native transfer'
    current=t.leases[h]
    t.leases[h]=(current[0],0)
    assert t.dispatch(dict(op='poll',many=True),None)['jobs'][0]['h']==h, 'expired worker must be recoverable'
    t.leases[h]=current
    assert t.dispatch(p,None)['native']
    reject(lambda:t.dispatch(dict(p,op='next'),None))
    assert t.dispatch(dict(worker,op='next'),None)['offset']==0
    t.agent_signal.clear()
    t.dispatch(dict(worker,op='fallback'),None)
    assert t.agent_signal.is_set() and t.dispatch(dict(op='poll',many=True),None)['jobs'][0]['h']==h
    reject(lambda:t.dispatch(dict(worker,op='next'),None))
    assert not t.dispatch(p,None)

    assert t.folder(h).parent==target and not (root/'thunder'/h).exists()
    assert push(0,0,blob)['offset']==MAX
    t=Thunder(app,env)
    assert t.dispatch(dict(p,op='next'),None)['offset']==MAX
    part=t.folder(h)/'.part-0'
    part.rename(part.with_suffix('.old'))
    part.write_bytes(b'x'*MAX)
    reject(lambda:push(0,MAX,b'end!'))
    assert t.row(h)['detail'].startswith('错误')
    app.db.execute("update thunder_jobs set detail='' where h=?",(h,))
    part.unlink()
    part.with_suffix('.old').rename(part)
    assert push(0,MAX,b'end!')['done']
    assert (t.folder(h)/'one.mp4').read_bytes()==blob+b'end!'
    assert t.folder('c'*40).parent==root/'thunder'
    print('Direct transfer, restart, replacement rejection and legacy route passed')

    import json
    db=app.db
    db.execute("update tasks set phase='cleanup' where h=?",(h,))
    db.execute('create table qb_copies(h text,source text,name text,identity text)')
    db.execute('create table qb_manifest(h text,files text)')
    app.identity=lambda p:t.signature(p)
    app.download_inventory=lambda *args: {}
    checked=[]
    app.check_download=lambda *args:checked.append(args[-1])
    sig=app.identity(t.folder(h)/'one.mp4')
    video=target/'movie.mp4'
    video.write_bytes(b'published')
    db.execute('insert into qb_copies values(?,?,?,?)',(h,sig,video.name,app.identity(video)))
    db.execute('insert into qb_manifest values(?,?)',(h,json.dumps(dict(entries={'one.mp4':sig},subs={}))))
    task=dict(h=h)
    def reject_missing(*args):raise ValueError('missing segment')
    app.check_segments=reject_missing
    plain=db.execute('select files from qb_manifest where h=?',(h,)).fetchone()[0]
    split=json.dumps(dict(json.loads(plain),segments={'other.mp4':['b.mp4',20]}))
    db.execute('update qb_manifest set files=? where h=?',(split,h))
    reject(lambda:t.cleanup(task,t.row(h),target,ValueError))
    assert not db.execute('select authorized from thunder_source where h=?',(h,)).fetchone()[0]
    db.execute('update qb_manifest set files=? where h=?',(plain,h))
    checked.clear()
    assert t.cleanup(task,t.row(h),target,ValueError)=='cleanup'
    assert checked==[True] and t.folder(h).exists()
    clean=t.dispatch(dict(op='poll'),None)
    assert clean['action']=='cleanup' and clean['tid']=='987'
    t.dispatch(dict(clean,op='cleaned',deleted=False),None)
    reject(lambda:t.cleanup(task,t.row(h),target,ValueError))
    db.execute("update tasks set error='retry' where h=?",(h,))
    t.retry(h)
    db.execute("update tasks set error='' where h=?",(h,))
    assert not t.dispatch(dict(op='poll'),None)
    assert t.cleanup(task,t.row(h),target,ValueError)=='cleanup'
    t.dispatch(dict(clean,op='cleaned',deleted=True),None)
    t.dispatch(dict(clean,op='cleaned',deleted=True),None)
    video.rename(target/'old.mp4')
    video.write_bytes(b'impostor')
    reject(lambda:t.cleanup(task,t.row(h),target,ValueError))
    assert (t.folder(h)/'one.mp4').exists()
    video.unlink()
    (target/'old.mp4').rename(video)
    db.execute('update qb_manifest set files=? where h=?',(split,h))
    reject(lambda:t.cleanup(task,t.row(h),target,ValueError))
    assert (t.folder(h)/'one.mp4').exists()
    db.execute('update qb_manifest set files=? where h=?',(plain,h))
    assert t.cleanup(task,t.row(h),target,ValueError)=='done'
    assert not t.folder(h).exists()
    assert not t.dispatch(dict(op='poll'),None)
    assert t.cleanup(task,t.row(h),target,ValueError)=='done'
    db.execute("update thunder_source set authorized=0,ack=2 where h=?",(h,))
    assert not t.dispatch(dict(op='poll'),None)
    assert t.cleanup(task,t.row(h),target,ValueError)=='cleanup'
    old=t.dispatch(dict(op='poll'),None)
    assert old['tid']=='987'
    t.dispatch(dict(old,op='cleaned',deleted=True),None)
    assert t.cleanup(task,t.row(h),target,ValueError)=='done'
    print('PASS worker fallback, authorized whole-task cleanup and idempotent NAS cleanup')

    # An unfinished earlier job must not delay the second or third.
    batch=['1'*40,'2'*40,'3'*40]
    for key in batch:
        t.assign(key,estimate=2**30)
        db.execute("insert into tasks values(?,'waiting','')",(key,))
    def pollmany():return t.dispatch(dict(op='poll',many=True),None)['jobs']
    def reserve(free,held):return t.dispatch(dict(op='reserve',free=free,held=held),None)['wanted']
    assert not pollmany()
    assert list(reserve(2**31,{}))==batch[:1]
    assert not pollmany()
    want=reserve(4*2**30,{})
    assert len(want)==3
    assert reserve(4*2**30-sum(want.values()),want)==want
    jobs=pollmany()
    assert [j['h'] for j in jobs]==batch
    # A slow cleanup must not starve active downloads. A changed destination
    # subtitle after the VM receipt must preserve the entire NAS copy.
    legacy='c'*40
    db.execute("update tasks set phase='cleanup' where h=?",(legacy,))
    folder=t.folder(legacy)
    entries={file.name:app.identity(file) for file in folder.iterdir()}
    db.execute('insert into qb_copies values(?,?,?,?)',(legacy,entries['one.mp4'],video.name,app.identity(video)))
    db.execute('insert into qb_manifest values(?,?)',(legacy,json.dumps(dict(entries=entries,subs={'new.srt':'one.srt'}))))
    app.file_hash=lambda file:hashlib.sha256(file.read_bytes()).digest()
    sub=target/'new.srt'
    sub.write_bytes(b'sub')
    assert t.cleanup(dict(h=legacy),t.row(legacy),target,ValueError)=='cleanup'
    pending=pollmany()
    assert pending[0]['action']=='cleanup' and pending[1:]==jobs
    t.dispatch(dict(pending[0],op='cleaned',deleted=True),None)
    sub.write_bytes(b'bad')
    reject(lambda:t.cleanup(dict(h=legacy),t.row(legacy),target,ValueError))
    assert all((folder/name).exists() for name in entries)
    sub.write_bytes(b'sub')
    (folder/'one.mp4').unlink()  # Interrupted NAS cleanup.
    assert t.cleanup(dict(h=legacy),t.row(legacy),target,ValueError)=='done'
    print('PASS concurrent cleanup, negative ack retry, stale destination and interrupted cleanup')
    t.worker_signal.clear()
    for i,j in enumerate(jobs):
        j.update(tid=str(100+i))
        t.dispatch(dict(j,op='progress',pct=1,total=2**30,received=0),None)
    assert t.worker_signal.is_set(), 'release holds as soon as the job is claimed'
    assert not reserve(4*2**30-sum(want.values()),want)
    assert t.dispatch(dict(jobs[2],op='finish'),None)['turn']
    assert not t.dispatch(dict(jobs[1],op='finish'),None)['turn']
    assert [j['h'] for j in pollmany()]==[batch[0],batch[2]], 'continue downloads but skip the waiting transfer'
    assert t.dispatch(dict(jobs[1],op='plan'),None)['wait']
    t.worker_seen=None
    t.dispatch(dict(jobs[2],op='plan',files=[dict(name='first.mp4',size=1)]),None)
    assert not t.dispatch(dict(jobs[0],op='finish'),None)['turn']
    assert [j['h'] for j in pollmany()]==[batch[2]]
    t.agent_signal.clear()
    assert t.dispatch(dict(jobs[2],op='chunk',index=0,offset=0,digest=hashlib.sha256(b'x').hexdigest()),b'x')['done']
    assert t.agent_signal.is_set() and [j['h'] for j in pollmany()]==[batch[1]]
    print('PASS suppress redundant native and queued transfer polls, fast handoff and lease recovery')
    assert t.dispatch(dict(jobs[1],op='finish'),None)['turn']
    assert not t.dispatch(dict(jobs[0],op='finish'),None)['turn']
    print('PASS bounded reservations, parallel admission, completion order 3-2-1')

    active=next(x for x in t.failure_audit_plan()['claims'] if x['h']==jobs[0]['h'])
    assert active['scope']=='active'
    assert t.dispatch(dict(active,op='failureAuditReport',status='wait',received=0),None)['accepted']
    t.dispatch(dict(jobs[0],op='error',reason='ed2k'),None)
    assert 'ED2K' in t.row(jobs[0]['h'])['detail']
    assert db.execute('SELECT error FROM tasks WHERE h=?',(jobs[0]['h'],)).fetchone()[0]==t.row(jobs[0]['h'])['detail']
    t.dispatch(dict(jobs[1],op='error',reason=['untrusted']),None)
    assert 'untrusted' not in t.row(jobs[1]['h'])['detail']
    print('PASS typed download errors and safe fallback')

    e='8'*40
    uri='ed2k://|file|LAB-813-LTX.mp4|12410181|'+'a'*32+'|/'
    db.execute("insert into tasks values(?,'waiting','')",(e,))
    t.assign(e,uri)
    old=t.row(e)['nonce']
    claim=dict(h=e,tid='37',nonce=old)
    t.dispatch(dict(claim,op='progress',pct=0),None)
    for failure in ({},{'received':False},{'received':0,'total':999}):
        t.dispatch(dict(claim,op='error',reason='ed2k',**failure),None)
        db.execute('update tasks set error=? where h=?',(t.row(e)['detail'],e))
        assert not t.resubmit_ed2k(e,'37')
        t.retry(e)
        db.execute("update tasks set error='' where h=?",(e,))
    t.dispatch(dict(claim,op='error',reason='ed2k',received=0,total=12410181),None)
    db.execute('update tasks set error=? where h=?',(t.row(e)['detail'],e))
    assert not t.resubmit_ed2k(e,'38')
    for col in ('received','finished'):
        db.execute(f'update thunder_space set {col}=1 where h=?',(e,))
        assert not t.resubmit_ed2k(e,'37')
        db.execute(f'update thunder_space set {col}=0 where h=?',(e,))
    assert t.resubmit_ed2k(e,'37') and not t.resubmit_ed2k(e,'37')
    assert db.execute('SELECT phase FROM tasks WHERE h=?',(e,)).fetchone()[0]=='queued'
    assert t.row(e)['nonce']!=old and not t.row(e)['tid']
    retired=db.execute("SELECT h,nonce,tid,received,reason FROM thunder_retired_claims WHERE h=?",(e,)).fetchone()
    assert tuple(retired)==(e,old,'37',0,'resubmit-ed2k')
    before=[tuple(x) for x in db.execute('SELECT * FROM tasks')],[tuple(x) for x in db.execute('SELECT * FROM thunder_jobs')],[tuple(x) for x in db.execute('SELECT * FROM thunder_space')]
    plan=t.dispatch({'op':'failureAuditPlan'},None)['claims']
    assert any(x['h']==e and x['nonce']==old and x['tid']=='37' and x['scope']=='retired' for x in plan)
    obs=dict(op='failureAuditReport',h=e,nonce=old,tid='37',status='error',received=0)
    assert t.dispatch(obs,None)['accepted']
    assert not t.dispatch(dict(obs,tid='999'),None)['accepted']
    assert Thunder.failure_summary(db)['observed']['retired']['error']==1
    unmatched=dict(op='failureAuditDiscover',h='e'*40,nonce='f'*32,tid='99',status='error',received=0)
    assert t.dispatch(unmatched,None)['accepted']
    assert Thunder.failure_summary(db)['observed']['unmatched-local-claim']['error']==1
    db.execute('UPDATE thunder_failure_observations SET observed=0 WHERE h=?',(unmatched['h'],))
    assert Thunder.failure_summary(db)['stale']['unmatched-local-claim']==1
    assert any(r['tid']=='99' for r in t.failure_audit_plan()['claims'])
    assert t.dispatch(dict(unmatched,op='failureAuditReport',status='missing',received=None),None)['accepted']
    assert not any(r['tid']=='99' for r in t.failure_audit_plan()['claims'])

    reject(lambda:t.dispatch(dict(obs,received=-1),None))
    after=[tuple(x) for x in db.execute('SELECT * FROM tasks')],[tuple(x) for x in db.execute('SELECT * FROM thunder_jobs')],[tuple(x) for x in db.execute('SELECT * FROM thunder_space')]
    assert before==after
    db.execute('SAVEPOINT isolated_audit_schedule')
    try:
        for i in range(10):
            h=('%040x'%(1000+i));nonce=('%032x'%(1000+i));tid=str(1000+i)
            db.execute("INSERT INTO thunder_retired_claims VALUES(?,?,?,?,?,?,?)",(h,nonce,tid,1,0,'resubmit-ed2k',1))
            if i<6:db.execute("INSERT INTO thunder_failure_observations VALUES(?,?,?,?,?,?,?)",(h,nonce,tid,'retired','error',0,1))
        claims=t.failure_audit_plan()['claims']
        assert len(claims)==6 and any(int(x['tid'])>=1006 for x in claims)
        assert set(range(1006,1010))<={int(x['tid']) for x in claims}
    finally:
        db.execute('ROLLBACK TO isolated_audit_schedule')
        db.execute('RELEASE isolated_audit_schedule')
    print('PASS retired claim is preserved and audit only writes observation metadata; unseen-first bounded scheduling')

    reject(lambda:t.dispatch(dict(claim,op='progress',pct=0),None))
    assert not any(j['h']==e for j in pollmany())
    print('PASS explicit ED2K resubmit, stale claim, partial bytes and reservation guards')

    db.execute("UPDATE tasks SET phase='waiting' WHERE h=?",(e,))
    claim.update(nonce=t.row(e)['nonce'],tid='40')
    for received in (53,0):
        t.dispatch(dict(claim,op='progress',pct=0,total=12410181,received=received),None)
    def stored():return db.execute("select received from thunder_space where h=?",(e,)).fetchone()[0]
    assert stored()==53
    t.dispatch(dict(claim,op='progress',pct=0,received=57),None)
    assert stored()==57
    for n in (0,89):
        t.dispatch(dict(claim,op='error',reason='ed2k',received=n),None)
        assert stored()==max(57,n)
        db.execute('update tasks set error=? where h=?',(t.row(e)['detail'],e))
        assert not t.resubmit_ed2k(e,'40')
        t.retry(e)
        db.execute("update tasks set error='' where h=?",(e,))
    print('PASS download byte high-water mark and final failure progress')

    from unittest.mock import patch
    import thunder
    # Both old SSD routes and new direct routes must reject unowned files.
    key='b'*40
    t.assign(key)
    db.execute("insert into tasks values(?,'waiting','')",(key,))
    p=dict(h=key,tid='777',nonce=t.row(key)['nonce'])
    t.dispatch(dict(p,op='progress',pct=100),None)
    t.dispatch(dict(p,op='plan',files=[dict(name='new.mp4',size=MAX+4)]),None)
    assert push(0,0,blob)['offset']==MAX
    folder=t.folder(key)
    part=folder/'.part-0'
    part.rename(folder/'saved')
    part.write_bytes(blob)
    reject(lambda:push(0,MAX,b'end!'))
    part.unlink()
    (folder/'saved').rename(part)
    db.execute("update thunder_jobs set detail='' where h=?",(key,))
    rename=thunder.exchange
    def race(a,b,flag):
        b.write_bytes(b'unrelated')
        rename(a,b,flag)
    with patch.object(thunder,'exchange',race):
        try:push(0,MAX,b'end!')
        except FileExistsError:pass
        else:raise AssertionError('replacement allowed')
    assert (folder/'new.mp4').read_bytes()==b'unrelated'
    assert '读写失败' in t.row(key)['detail']
    assert part.stat().st_size==MAX+4 and not t.row(key)['ready']
    print('PASS SSD part substitution and no-clobber publication')

from thunder import series,join_mp4
from unittest.mock import patch
import shutil,subprocess
import bridge
from thunder import ed2k_name
assert ed2k_name('ABC-123.mp4','ABC-123(1).mp4','a'*40)
assert not ed2k_name('ABC-123.mp4','ABC-124(1).mp4','a'*40)
assert bridge.kirari_code('Kirari Vol 3 – Example (MKD-03)')=='MKD-S03'
assert not bridge.kirari_code('Kirari Vol 3 – Example (MKD-04)')
for bad in ['4k688.com@112626_01-10MU.mp4','112726_01-10MU-part1.mp4','112726_01-10MU-2.mp4']:
    try:bridge.Bridge.check_title({'code':'112726-01'},Path(bad))
    except bridge.Stop:pass
    else:raise AssertionError(bad)
for code,name in [('112726-01','4k688.com@112726_01-10MU.mp4'),('052015-881','Caribbean-052015-881-HD.mp4'),('021014-540','3xplanet_021014-540-carib-high_1.mp4'),('032715-004','002_3xplanet_1pondo  032715_004.mp4'),('092415-159','1pon-092415_159-1080p.mp4'),
                  ('MKD-S03','Kirari Vol 3 – Example (MKD-03).avi'),('HEYDOUGA-4030-1635','heydouga4030-1635.mp4')]:
    bridge.Bridge.check_title({'code':code},Path(name))
try:bridge.Bridge.check_title({'code':'032715-001'},Path('1pondo-032715_004.mp4'))
except bridge.Stop:pass
else:raise AssertionError('mismatched date')
assert series([dict(name='489155.com@FC2PPV-5030655-1.mp4'),dict(name='FC2PPV-5030655-2.mp4')])=='FC2PPV-5030655'
assert not series([dict(name='489155.com@FC2PPV-5030655-1.mp4'),dict(name='FC2PPV-5030656-2.mp4')])
for base in ['heydouga4030-1635-{}.wmv','489155.com@FC2PPV-4949097-{}-C.mp4','FC2-PPV-4856696_{}.mp4']:
    seq=[dict(name=base.format(i)) for i in range(1,4)]
    assert series(seq) and series(seq[:2])
    for bad in [seq[:1],seq[::2],seq[::-1],seq+seq,seq+[dict(name='other_4.mp4')]]:
        assert not series(bad)
print('PASS exact split series, gap, duplicate, mixed names and order')
if shutil.which('ffmpeg') and shutil.which('ffprobe'):
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp).resolve()
        def make(n,rate,size='160x120'):
            p=root/f'ABC-123_{n}.mp4'
            subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i',
                'color=black:s='+size+':r='+str(rate),'-f','lavfi','-i','anullsrc=r=48000',
                '-t','2','-c:v','libx264','-c:a','aac',str(p)],check=True)
            return p
        one=make(1,27)
        for n,rate in [(2,27),(3,28)]:
            two=make(n,rate)
            out=root/f'merged{n}.mp4'
            assert abs(join_mp4([one,two],out,root)-4)<0.1
            assert int(thunder.streams(out)[0]['nb_frames'])==2*(27+rate)
        reject(lambda:join_mp4([one,make(4,27,'320x240')],root/'wrong.mp4',root))
        assert not (root/'wrong.mp4').exists()
        print('PASS real FFmpeg 27+27, 27+28, changed resolution and frame totals')

with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp).resolve()
    db=sqlite3.connect(':memory:',isolation_level=None)
    db.row_factory=sqlite3.Row
    db.execute('CREATE TABLE tasks(h TEXT,phase TEXT,error TEXT)')
    t=Thunder(SimpleNamespace(state=root,db=db),{})
    h='d'*40
    db.execute("INSERT INTO tasks VALUES(?,'waiting','')",(h,))
    db.execute("INSERT INTO thunder_jobs(h,files) VALUES(?,'[{}]')",(h,))
    try:
        with t.library_write():raise AssertionError('transfer interrupted')
    except thunder.WriterBusy:pass
    db.execute('UPDATE thunder_jobs SET ready=1')
    with t.library_write():assert not t.transfer_turn(h)
    assert t.transfer_turn(h)
    for n in range(3):
        stage=root/('.joining-'+str(n)*24)
        output=root/f'out{n}.mp4'
        stage.write_bytes(b'complete')
        record=(stage.name,'{}',t.signature(stage),100.0)
        db.execute('insert into thunder_merge_pending values(?,?,?,?,?)',(str(n),*record))
        if n:stage.rename(output)
        if n==2:
            output.write_bytes(b'wrong')
            reject(lambda:t.commit_merge(str(n),root,output,{},record))
            assert output.read_bytes()==b'wrong'
        else:
            assert t.commit_merge(str(n),root,output,{},record)==100.0
            assert output.read_bytes()==b'complete'
    assert db.execute('select count(*) from thunder_merges').fetchone()[0]==2
    print('PASS writer admission, recovery before/after rename and changed output refusal')
