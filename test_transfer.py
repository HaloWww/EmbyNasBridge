"""Run Windows PowerShell against the real HTTP handler on loopback only."""
import hashlib,os,secrets,sqlite3,subprocess,tempfile,threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from thunder import Thunder,MAX,BATCH

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_POST(self):bridge.handle(self)

if os.name!='nt':
    print('SKIP Windows PowerShell required')
    raise SystemExit

with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp).resolve()
    key=secrets.token_hex(32)
    (root/'thunder.key').write_text(key)
    src=Path(__file__).with_name('transfer.ps1').read_text(encoding='utf8')
    # Sandbox the path in a disposable copy. Never use installed Agent credentials.
    path=r"$script:downloads='T:\Downloads'"
    assert src.count(path)==1
    script=root/'transfer.ps1'
    script.write_text(src.replace(path,"$script:downloads=$PSScriptRoot"),encoding='utf-8-sig')
    db=sqlite3.connect(':memory:',check_same_thread=False,isolation_level=None)
    db.row_factory=sqlite3.Row
    db.execute("create table tasks(h text,phase text,error text)")
    bridge=Thunder(SimpleNamespace(db=db,state=root,ssd=root,wake=threading.Event()),{'SSD_RESERVE_GIB':'0'})
    with ThreadingHTTPServer(('127.0.0.1',0),Handler) as server:
        threading.Thread(target=server.serve_forever,daemon=True).start()
        def run():
            return subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-File',str(script),
                '-Once','-TestEndpoint',f'http://127.0.0.1:{server.server_port}/thunder','-TestKey',key],
                capture_output=True,timeout=45)
        def start(h,files):
            bridge.dispatch(dict(op='poll'),None)
            bridge.assign(h)
            db.execute("insert into tasks values(?,'waiting','')",(h,))
            claim=dict(h=h,tid='1',nonce=bridge.row(h)['nonce'])
            bridge.dispatch(dict(claim,op='progress',pct=100),None)
            bridge.dispatch(dict(op='worker'),None)
            plan=dict(claim,op='plan',native=True,files=files)
            assert bridge.dispatch(plan,None)['native']
            return claim
        try:
            h='1'*40
            folder=root/h/'subdir'
            folder.mkdir(parents=True)
            data=b'A'*MAX+b'B'*BATCH+b'end'
            (folder/'movie.mp4').write_bytes(data)
            (folder/'movie.srt').write_bytes(b'sub')
            (folder/'ad.txt').write_text('ignore')
            claim=start(h,[dict(name='movie.mp4',size=len(data)),dict(name='movie.srt',size=3)])
            first=data[:MAX]
            bridge.dispatch(dict(claim,op='chunk',offset=0,index=0,digest=hashlib.sha256(first).hexdigest()),first)
            result=run()
            assert result.returncode==0 and bridge.row(h)['ready'],result.stderr[-800:]
            assert f'bytes={len(data)-MAX+3} '.encode() in result.stdout
            dest=bridge.folder(h)
            assert (dest/'movie.mp4').read_bytes()==data and (dest/'movie.srt').read_bytes()==b'sub'
            assert not (dest/'ad.txt').exists()
            print('PASS native PowerShell resume, 32 MiB batch, subtitle, exact bytes and extra-file exclusion')
            h='2'*40
            for subdir in ('a','b'):
                (root/h/subdir).mkdir(parents=True)
                (root/h/subdir/'same.mp4').write_bytes(b'abc')
            start(h,[dict(name='same.mp4',size=3)])
            result=run()
            assert result.returncode and h in bridge.fallback and not bridge.row(h)['ready']
            assert not list(bridge.folder(h).iterdir())
            print('PASS duplicate native filenames refused and client fallback released')
        finally:
            server.shutdown()
            db.close()
