from types import SimpleNamespace
import sqlite3,tempfile,secrets,threading,subprocess
from pathlib import Path
from http.server import BaseHTTPRequestHandler,HTTPServer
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
    with HTTPServer(('127.0.0.1',0),Handler) as http:
        threading.Thread(target=http.serve_forever,daemon=True).start()
        subprocess.run(['node','test_agent.cjs','http://127.0.0.1:'+str(http.server_port)+'/thunder',key,h],check=True,timeout=20)
        http.shutdown()
    assert (t.folder(h)/'ABC-123.mp4').read_bytes()==b'A'*33554465
    assert (t.folder(h)/'ABC-123.zh.srt').read_bytes()==b'B'*41
    print('HTTP round trip OK')
