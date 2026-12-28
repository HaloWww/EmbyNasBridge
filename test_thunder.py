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
    assert not t.row(h)
    assert not t.dispatch(dict(op='poll'),None)
    env['THUNDER_FIRST']='no'
    t.assign(h)
    assert not t.row(h)
    env['THUNDER_FIRST']='yes'
    t.assign(h)
    app.db.execute("insert into tasks values(?,'waiting','')",(h,))
    p=t.dispatch(dict(op='poll'),None)
    p.update(tid='123',op='progress',pct=23)
    t.dispatch(p,None)
    notes=[]
    app.note=lambda task,msg,pct=None,extra='':notes.append((msg,pct,extra))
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
    assert t.dispatch(p,None)['native']
    reject(lambda:t.dispatch(dict(p,op='next'),None))
    assert t.dispatch(dict(worker,op='next'),None)['offset']==0
    t.dispatch(dict(worker,op='fallback'),None)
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
    db.execute('create table qb_copies(h text,source text)')
    db.execute('create table qb_manifest(h text,files text)')
    app.identity=lambda p:t.signature(p)
    app.download_inventory=lambda *args: {}
    checked=[]
    app.check_download=lambda *args:checked.append(args[-1])
    sig=app.identity(t.folder(h)/'one.mp4')
    db.execute('insert into qb_copies values(?,?)',(h,sig))
    db.execute('insert into qb_manifest values(?,?)',(h,json.dumps(dict(entries={'one.mp4':sig}))))
    task=dict(h=h)
    assert t.cleanup(task,t.row(h),target,ValueError)=='cleanup'
    assert checked==[True] and t.folder(h).exists()
    clean=t.dispatch(dict(op='poll'),None)
    assert clean['action']=='cleanup' and clean['tid']=='987'
    t.dispatch(dict(clean,op='cleaned',deleted=True),None)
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
    for i,j in enumerate(jobs):
        j.update(tid=str(100+i))
        t.dispatch(dict(j,op='progress',pct=1,total=2**30,received=0),None)
    assert not reserve(4*2**30-sum(want.values()),want)
    assert t.dispatch(dict(jobs[2],op='finish'),None)['turn']
    assert not t.dispatch(dict(jobs[1],op='finish'),None)['turn']
    assert t.dispatch(dict(jobs[1],op='plan'),None)['wait']
    t.worker_seen=None
    t.dispatch(dict(jobs[2],op='plan',files=[dict(name='first.mp4',size=1)]),None)
    assert not t.dispatch(dict(jobs[0],op='finish'),None)['turn']
    assert t.dispatch(dict(jobs[2],op='chunk',index=0,offset=0,digest=hashlib.sha256(b'x').hexdigest()),b'x')['done']
    assert t.dispatch(dict(jobs[1],op='finish'),None)['turn']
    assert not t.dispatch(dict(jobs[0],op='finish'),None)['turn']
    print('PASS bounded reservations, parallel admission, completion order 3-2-1')

    t.dispatch(dict(jobs[0],op='error',reason='ed2k'),None)
    assert 'ED2K' in t.row(jobs[0]['h'])['detail']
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
    t.dispatch(dict(claim,op='error',reason='ed2k'),None)
    db.execute('update tasks set error=? where h=?',(t.row(e)['detail'],e))
    assert not t.resubmit_ed2k(e,'38')
    for col in ('received','finished'):
        db.execute(f'update thunder_space set {col}=1 where h=?',(e,))
        assert not t.resubmit_ed2k(e,'37')
        db.execute(f'update thunder_space set {col}=0 where h=?',(e,))
    assert t.resubmit_ed2k(e,'37') and not t.resubmit_ed2k(e,'37')
    assert t.row(e)['nonce']!=old and not t.row(e)['tid']
    reject(lambda:t.dispatch(dict(claim,op='progress',pct=0),None))
    assert not any(j['h']==e for j in pollmany())
    print('PASS explicit ED2K resubmit, stale claim, partial bytes and reservation guards')
