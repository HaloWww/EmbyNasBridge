from types import SimpleNamespace
import hashlib,json,urllib.request,urllib.error,concurrent.futures
import thunder
import sqlite3,tempfile,secrets,threading,subprocess
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from thunder import Thunder
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_POST(self):t.handle(self)
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp).resolve()
    key=secrets.token_hex(32)
    (root/'thunder.key').write_text(key)
    db=sqlite3.connect(':memory:',check_same_thread=False,isolation_level=None)
    db.row_factory=sqlite3.Row
    db.execute("create table tasks(h text,phase text,error text)")
    app=SimpleNamespace(db=db,state=root,ssd=root,wake=threading.Event())
    t=Thunder(app,dict(SSD_RESERVE_GIB='0'))
    h='c'*40
    t.dispatch(dict(op='poll'),None)
    t.assign(h)
    db.execute("insert into tasks values(?,'waiting','')",(h,))
    with ThreadingHTTPServer(('127.0.0.1',0),Handler) as http:
        threading.Thread(target=http.serve_forever,daemon=True).start()
        subprocess.run(['node','test_agent.cjs','http://127.0.0.1:'+str(http.server_port)+'/thunder',key,h],check=True,timeout=20)
        # Deterministic out-of-order delivery with small isolated test batches.
        thunder.MAX=1024
        thunder.BATCH=8192
        h='f'*40
        t.assign(h)
        db.execute("insert into tasks values(?,'waiting','')",(h,))
        job=t.dispatch(dict(op='poll'),None)
        job.update(tid='422',op='progress',pct=100)
        t.dispatch(job,None)
        t.dispatch(dict(job,op='plan',files=[dict(name='order.mp4',size=24576)]),None)
        def send(i,bad=False):
            data=bytes([i+1])*8192
            header=dict(job,key=key,op='chunk',batch=True,window=3,index=0,offset=i*8192,
                        digest='0'*64 if bad else hashlib.sha256(data).hexdigest())
            req=urllib.request.Request('http://127.0.0.1:'+str(http.server_port)+'/thunder',
                data=json.dumps(header).encode()+b'\n'+data,headers={'Connection':'close'})
            with urllib.request.urlopen(req,timeout=15) as r:return json.load(r)
        try:send(0,True)
        except urllib.error.HTTPError as err:assert err.code==400
        else:raise AssertionError('corrupt upload accepted')
        assert not (t.folder(h)/'.part-0').exists()
        early=threading.Event()
        original=t.wait_for_previous
        def observe(p):
            if p['offset']==16384:early.set()
            return original(p)
        t.wait_for_previous=observe
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            last=pool.submit(send,2)
            assert early.wait(3)
            middle=pool.submit(send,1)
            assert send(0)['offset']==8192
            assert middle.result()['offset']==16384 and last.result()['done']
        assert (t.folder(h)/'order.mp4').read_bytes()==b''.join(bytes([i])*8192 for i in (1,2,3))
        print('PASS corrupted first batch rejected and out-of-order arrivals serialized')
        # Exercise two real, concurrently waiting loopback HTTP handlers.
        import time
        pending='d'*40
        t.assign(pending,estimate=2048)
        db.execute("insert into tasks values(?,'waiting','')",(pending,))
        def call(op,**opts):
            payload=json.dumps(dict(op=op,key=key,**opts)).encode()+b'\n'
            with urllib.request.urlopen('http://127.0.0.1:'+str(http.server_port)+'/thunder',data=payload,timeout=5) as r:
                return json.load(r)
        t.worker_signal.clear()
        t.agent_signal.clear()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            agent=pool.submit(call,'poll',many=True,wait=True)
            worker=pool.submit(call,'worker',many=True,wait=True)
            time.sleep(.1)
            assert not agent.done() and not worker.done()
            start=time.perf_counter()
            t.worker_signal.set()
            assert worker.result(timeout=1)['waited']
            plan=call('reserve',held={},free=2**40)
            assert pending in plan['wanted'] and not agent.done()
            start_ack=time.perf_counter()
            call('reserve',held=plan['wanted'],free=2**40-sum(plan['wanted'].values()))
            assert any(x['h']==pending for x in agent.result(timeout=1)['jobs'])
            end=time.perf_counter()
            print('PASS loopback wake to Agent %.1f ms, reserve acknowledgement to Agent %.1f ms'%(
                  1000*(end-start),1000*(end-start_ack)))
        http.shutdown()
    assert (t.folder('c'*40)/'ABC-123.mp4').read_bytes()==b'A'*33554465
    assert (t.folder('c'*40)/'ABC-123.zh.srt').read_bytes()==b'B'*41
    print('HTTP round trip OK')
