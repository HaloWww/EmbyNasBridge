"""Real HTTP lifecycle with isolated writable paths; no external downloads."""
import os, sys, tempfile, subprocess, socket, time, requests
from pathlib import Path

def free():
    with socket.socket() as s:
        s.bind(('127.0.0.1',0))
        return s.getsockname()[1]

def launch():
    p=subprocess.Popen([sys.executable,'bridge.py'],env=env)
    for _ in range(100):
        try:
            if client.get(url,timeout=.5).ok:return p
        except requests.ConnectionError:pass
        if p.poll()!=None:raise RuntimeError('server exited')
        time.sleep(.05)
    p.terminate();p.wait()
    raise RuntimeError('timeout')

def call(path='read',expected=200,key='panel-pass-123',**params):
    r=client.post(url+'/settings/'+path,json=params,headers={'Authorization':'Bearer '+key},timeout=5)
    assert r.status_code==expected,(r.status_code,r.text[:180])
    assert 'panel-pass-123' not in r.text and env['TOKEN'] not in r.text
    return r.json() if expected!=401 else None

with socket.socket() as guard, tempfile.TemporaryDirectory() as tmp:
    # Reserve a non-listening loopback port so probes cannot reach real services.
    guard.bind(('127.0.0.1',0))
    unavailable='http://127.0.0.1:'+str(guard.getsockname()[1])
    client=requests.Session()
    client.trust_env=False
    env=dict(PATH=os.environ.get('PATH',''),JAVDB_COOKIE='',EMBY=unavailable+'/emby',EMBY_KEY='SECRET-EMBY',
             TOKEN='a'*64,PANEL_KEY='panel-pass-123',QB=unavailable,QB_LOCAL='yes',
             ALLOW_SHARED_DEVICE='yes',EMBY_LIBRARY='/movies',QB_SSD='/downloads',
             BIND='127.0.0.1',PORT=str(free()))
    for k in ('SSD','STATE','LIBRARY','STAGE','SCRATCH'):
        folder=Path(tmp)/k
        folder.mkdir(mode=0o700)
        env[k]=str(folder)
    url='http://127.0.0.1:'+env['PORT']
    p=launch()
    try:
        assert '管理中心' in client.get(url).text
        call(expected=401,key=env['TOKEN'])
        call('preview',401,key=env['TOKEN'])
        call('preview',400,revision='old')
        import bridge, json
        from unittest.mock import Mock, patch
        from preview_mode import FLAG
        opts={'EnableChapterImageExtraction':True,FLAG:False,'other':42}
        writes=[]
        def fake(path,data=None,**kw):
            if path=='Library/VirtualFolders':
                value=[dict(ItemId='7',Name='Test',Locations=['/movies'],LibraryOptions=opts.copy())]
            elif path=='ScheduledTasks':
                value=[dict(Key='RefreshChapterImages',State='Idle',Triggers=[dict(Type='DailyTrigger')])]
            else:
                assert path=='Library/VirtualFolders/LibraryOptions'
                payload=json.loads(data)
                assert payload['Id']=='7'
                opts.update(payload['LibraryOptions'])
                writes.append(opts[FLAG])
                return
            return Mock(json=lambda:value)
        with patch.dict(bridge.env,EMBY_LIBRARY='/movies'):
            obj=Mock(revision='r',emby=fake,read_env=bridge.env)
            def switch(**kw):return bridge.Bridge.preview_mode(obj,dict(revision='r',**kw))
            assert not switch()['scan'] and not writes
            for args in [dict(id='8',scan=True,before=False),dict(id='7',scan='yes',before=False),dict(id='7',scan=True,before=True)]:
                try:switch(**args)
                except bridge.Stop:pass
                else:raise AssertionError('stale or invalid preview change accepted')
            assert switch(id='7',scan=True,before=False)['scan']
            assert not switch(id='7',scan=False,before=True)['scan']
            assert writes==[True,False] and opts['other']==42
        print('PASS preview read, auth, stale setting, exact library and both modes')
        call('check-cookie',401,key=env['TOKEN'],value='a=b')
        assert call('check-cookie')['status']=='empty'
        verdict=call('check-cookie',value='not-a-secret')
        assert verdict['status']=='format' and 'not-a-secret' not in str(verdict)
        x=call()
        assert 'SECRET-EMBY' not in str(x)
        rev=x['revision']
        for invalid in [{'JAVDB_COOKIE':'bad-format'},{'POLL':'0'},{'QB':'https://example.com'},{'STATE':env['LIBRARY']},{'WATCH_DIR':env['SSD']},{'WATCH_INTERVAL':'0'},{'EMBY':'http://other'}]:
            call('save',400,revision=rev,changes=invalid)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));sock.listen()
            call('save',400,revision=rev,changes={'PORT':str(sock.getsockname()[1])})
        assert call()['revision']==rev
        # Re-entering the original key must count as explicit confirmation.
        call('save',400,revision=rev,changes={'EMBY':unavailable+':bad','EMBY_KEY':'SECRET-EMBY'})
        call('save',400,revision=rev,changes={'EMBY':unavailable+'/next'})
        rev=call('save',revision=rev,changes={'EMBY':unavailable+'/next','EMBY_KEY':'SECRET-EMBY'})['revision']
        print('PASS changed endpoint requires explicit secret and accepts the same value')
        call('history',401,key=env['TOKEN'])
        call('save',400,revision=rev,changes={'LTX_REPLACE':'yes'})
        rev=call('save',revision=rev,changes={'LTX_REPLACE':'yes','QB_PASSWORD':'private-test'},confirmed=['LTX_REPLACE'])['revision']
        history=call('history')
        assert 'LTX_REPLACE: no → yes' in str(history) and 'private-test' not in str(history)
        assert 'SECRET-EMBY' not in str(history)
        print('PASS change history admin only, secret filtering and destructive opt-in')
        normal=Path(tmp)/'normal'
        normal.mkdir()
        (normal/'sub').mkdir()
        for path in (normal,normal/'sub'):
            call('save',400,revision=rev,changes={'WATCH_DIR':str(normal),'WATCH_NORMAL_DIR':str(path)})
        rev=call('save',revision=rev,changes={'WATCH_NORMAL_DIR':str(normal)})['revision']
        assert call()['values']['WATCH_NORMAL_DIR']==str(normal)
        dest=Path(tmp)/'migrated'
        dest.mkdir(mode=0o700)
        port=free()
        x=call('save',revision=rev,changes={'PORT':str(port),'STATE':str(dest),'MAX_DOWNLOADS':'3','POLL':'3'})
        url='http://127.0.0.1:'+str(port)
        assert call()['values']['MAX_DOWNLOADS']=='3' and (dest/'tasks.db').exists()
        call('save',400,revision=rev,changes={'POLL':'4'})
        assert client.post(url+'/tasks',json={},headers={'Authorization':'Bearer '+env['TOKEN']}).json()==[]
        assert (Path(env['STATE'])/'panel.json').stat().st_mode&0o077==0
    finally:p.terminate();p.wait()
    p=launch()
    try:assert call()['values']['POLL']=='3' and call()['values']['WATCH_NORMAL_DIR']==str(normal)
    finally:p.terminate();p.wait()
    print('PASS auth isolation, redaction, rejected updates, port rebind, DB migration, stale edits, single port, persistence')
