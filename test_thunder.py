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
