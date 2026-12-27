"""Loopback installer checks. Does not install anything or change service settings."""
import hashlib, re, subprocess, threading, requests
from install_windows import server, HERE
from unittest.mock import patch
import tempfile, fnos_boot as boot
html=(HERE/'panel.html').read_text(encoding='utf8')
subprocess.run(['node','--check'],input=html.split('<script>')[1].split('</script>')[0].encode(),check=True)
for key in (HERE/'bridge.env.example').read_text(encoding='utf8').splitlines():
    if '=' in key and not key.startswith('#'):assert key.split('=')[0]+':' in html,key
print('PASS panel JS and settings coverage')
token='c'*64
http,path,done=server(token)
s=requests.Session()
s.trust_env=False
base='http://127.0.0.1:'+str(http.server_port)
with http:
    threading.Thread(target=http.serve_forever,daemon=True).start()
    try:
        assert s.get(base+'/').status_code==404
        js=s.get(base+path).text
        assert token not in js
        subprocess.run(['node','--check'],input=js.encode(),check=True)
        key=re.search(r"'X-Bridge-Setup':'([0-9a-f]{64})'",js)[1]
        headers={'X-Bridge-Setup':key}
        assert s.post(base+'/pair').status_code==403
        assert s.post(base+'/pair',headers={**headers,'Host':'wrong'}).status_code==403
        assert s.post(base+'/confirmed',headers=headers).status_code==410
        assert s.post(base+'/pair',headers=headers).text==token
        assert s.post(base+'/pair',headers=headers).status_code==410
        assert s.post(base+'/confirmed',headers=headers).ok and done.wait(2)
        with patch('install_windows.time.time',return_value=__import__('time').time()+600):
            assert s.get(base+path).status_code==404
        print('PASS loopback: JS, no token in source, unauthorized, host, expiry guard, single-use, ACK')
    finally:http.shutdown()
with tempfile.TemporaryDirectory() as d:
    from pathlib import Path
    base=Path(d)
    stage=base/'app/web-v04'
    stage.mkdir(parents=True)
    for name in ('bridge.py','panel.py','panel.html','preview_mode.py','thunder.py','scrape_cli.py'):(stage/name).touch()
    with patch.object(boot,'base',base),patch.object(boot.os,'geteuid',return_value=0,create=True),patch.object(boot.os,'umask'),patch.object(boot,'unit',base/'test.service'),patch.object(boot,'conf',base/'test.env'),patch.object(boot.requests,'Session') as session,patch.object(boot.subprocess,'run') as run:
        run.return_value.returncode=1
        r=session.return_value.post.return_value
        r.status_code=200
        r.json.return_value=[]
        session.return_value.get.return_value.json.return_value={'Items':[{'Path':boot.params['EMBY_LIBRARY']}]}
        def fail(cmd,**kw):
            if cmd[1]=='enable': raise RuntimeError('simulated failure')
            return subprocess.CompletedProcess(cmd,1)
        run.side_effect=fail
        try:boot.install(token,'e'*32,'test-admin-123')
        except RuntimeError:pass
        else:raise AssertionError('missing failure')
        assert not boot.unit.exists() and not boot.conf.exists()
        run.side_effect=None
        boot.install(token,'e'*32,'test-admin-123')
        assert boot.unit.read_text()==boot.template
        run.return_value.returncode=0
        boot.install(token,'')
        print('PASS isolated unit creation, rollback after simulated error and rerun')
