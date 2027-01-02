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
    env=dict(PATH=os.environ.get('PATH',''),PYTHONPATH=os.environ.get('PYTHONPATH',''),PYTHONDONTWRITEBYTECODE='1',
             JAVDB_COOKIE='',EMBY=unavailable+'/emby',EMBY_KEY='SECRET-EMBY',
             TOKEN='a'*64,PANEL_KEY='panel-pass-123',
             ALLOW_SHARED_DEVICE='yes',EMBY_LIBRARY='/movies',
             BIND='127.0.0.1',PORT=str(free()))
    for k in ('SSD','STATE','LIBRARY','STAGE','SCRATCH'):
        folder=Path(tmp)/k
        folder.mkdir(mode=0o700)
        env[k]=str(folder)
    share=Path(tmp)/'SMB'/'Downloads'
    share.mkdir(parents=True)
    (share/'sub').mkdir()
    env['THUNDER_SMB_ROOT']=str(share)
    agent_key=Path(env['STATE'])/'thunder.key'
    key_text='bc'*32
    agent_key.write_text(key_text+'\n')
    agent_key.chmod(0o600)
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
        assert x['values']['AUTO_PAUSE']=='no' and not x['pauseController']
        assert x['values']['HIGH_PROGRESS_PCT']=='90' and x['values']['HIGH_PROGRESS_MINUTES']=='30'
        for invalid in [{'HIGH_PROGRESS_PCT':'100'},{'HIGH_PROGRESS_PCT':'0'},{'HIGH_PROGRESS_MINUTES':'10081'},{'HIGH_PROGRESS_MINUTES':'0'},{'SLOW_KIB':'-1'},{'SLOW_MINUTES':'0'},{'SLOW_MINUTES':'1.5'},{'SLOW_MINUTES':'1441'},{'SLOW_REQUEUE':'1'},{'AUTO_PAUSE':'1'}]:
            call('save',400,revision=rev,changes=invalid)
        enabled=call('save',revision=rev,changes={'AUTO_PAUSE':'yes','SLOW_MINUTES':'12','SLOW_KIB':'235','HIGH_PROGRESS_PCT':'92','HIGH_PROGRESS_MINUTES':'45'})
        assert call()['values']['HIGH_PROGRESS_PCT']=='92' and enabled['values']['HIGH_PROGRESS_MINUTES']=='45'
        assert enabled['values']['AUTO_PAUSE']=='yes' and enabled['values']['SLOW_KIB']=='235'
        rev=call('save',revision=enabled['revision'],changes={'AUTO_PAUSE':'no','SLOW_REQUEUE':'yes'})['revision']
        print('PASS pause settings, legacy deletion rejected and live updates')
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
        rev=call('save',revision=rev,changes={'LTX_REPLACE':'yes','EMBY_KEY':'private-test'},confirmed=['LTX_REPLACE'])['revision']
        history=call('history')
        assert 'LTX_REPLACE: no → yes' in str(history) and 'private-test' not in str(history)
        assert 'SECRET-EMBY' not in str(history)
        print('PASS change history admin only, secret filtering and destructive opt-in')
        normal=Path(tmp)/'normal'
        normal.mkdir()
        (normal/'sub').mkdir()
        for path in (normal,normal/'sub'):
            call('save',400,revision=rev,changes={'WATCH_DIR':str(normal),'WATCH_NORMAL_DIR':str(path)})
        for path in (share,share/'sub',share.parent):
            call('save',400,revision=rev,changes={'WATCH_NORMAL_DIR':str(path)})
        rev=call('save',revision=rev,changes={'WATCH_NORMAL_DIR':str(normal)})['revision']
        assert call()['values']['WATCH_NORMAL_DIR']==str(normal)
        dest=Path(tmp)/'migrated'
        dest.mkdir(mode=0o700)
        agent_key.write_text('cd'*32)
        call('save',400,revision=rev,changes={'STATE':str(dest)})
        assert not list(dest.iterdir()) and call()['revision']==rev
        agent_key.write_text(key_text+'\n')
        with socket.socket() as occupied:
            occupied.bind(('127.0.0.1',0));occupied.listen()
            call('save',400,revision=rev,changes={'STATE':str(dest),'PORT':str(occupied.getsockname()[1])})
        assert not list(dest.iterdir()) and call()['revision']==rev
        port=free()
        x=call('save',revision=rev,changes={'PORT':str(port),'STATE':str(dest),'MAX_DOWNLOADS':'3','POLL':'3'})
        url='http://127.0.0.1:'+str(port)
        assert call()['values']['MAX_DOWNLOADS']=='3' and (dest/'tasks.db').exists()
        assert agent_key.read_bytes()==(dest/'thunder.key').read_bytes()
        assert (dest/'thunder.key').stat().st_mode&0o777==0o600
        assert key_text not in str(x)
        call('save',400,revision=rev,changes={'POLL':'4'})
        assert client.post(url+'/tasks',json={},headers={'Authorization':'Bearer '+env['TOKEN']}).json()==[]
        # Real client menu and panel HTTP against a migrated temporary DB: an old active
        # error must not disappear behind 125 newer completions or a historical cancellation.
        import sqlite3
        bad,closed='e'*40,'f'*40
        with sqlite3.connect(dest/'tasks.db') as fixture:
            fixture.executemany("INSERT INTO tasks VALUES(?,?,'LTX','new',?,?)",
                [(bad,'TEST-ERR','waiting','synthetic failure'),(closed,'TEST-HIST','cancelled','old failure')]+
                [(f'{i:040x}','TEST-OK','done','') for i in range(125)])
            fixture.execute("INSERT INTO events(h,code,stamp,level,detail) VALUES(?,?,1,'error',?)",(bad,'TEST-ERR','synthetic failure'))
        def paired(**payload):
            r=client.post(url+'/tasks',json=payload,headers={'Authorization':'Bearer '+env['TOKEN']},timeout=4)
            assert r.status_code==200,(r.status_code,r.text[:150])
            return r.json()
        assert len(paired())==100 and not any(t['error'] for t in paired())
        summary=paired(view='summary')
        assert summary['scope']=='bridge_all' and summary['total']==127 and summary['activeErrors']==summary['terminalWithError']==1
        assert 'TEST' not in str(summary) and 'synthetic' not in str(summary) and bad not in str(summary)
        page=paired(view='queue',page=0)
        overview=call('live',opened=[bad],page=0)
        detailed=overview['tasks']
        assert overview['counts']==dict(active=0,queued=0,failed=1,done=125)
        assert not overview['thunderOnline']
        assert detailed[0]['stageLabel']=='待处理' and not detailed[0]['canSwitch']
        assert call('live',status='failed')['total']==1
        assert call('live',status='done',page=100)['page']==6
        assert call('live',status='active')['total']==call('live',status='queued')['total']==0
        filtered=call('live',status='failed',search='test-ok')
        assert filtered['total']==0 and filtered['counts']==overview['counts']
        call('live',400,status='unknown')
        call('live',400,status=[])
        assert [r['h'] for r in page['rows']]==[r['h'] for r in detailed] and page['rows'][0]['h']==bad
        assert detailed[0]['error']==detailed[0]['events'][0]['detail'] and detailed[0]['events'][0]['ref']==bad[:12]
        ids=[r['h'] for n in range(7) for r in paired(view='queue',page=n)['rows']]
        assert len(ids)==len(set(ids))==127 and ids[-1]==closed
        assert paired(view='queue',page=999)['page']==6
        assert client.post(url+'/tasks',json={'view':'summary'}).status_code==401
        assert client.post(url+'/tasks',json={'view':'queue','page':-1},headers={'Authorization':'Bearer '+env['TOKEN']}).status_code==400
        assert paired(h=bad)[0]['error']=='synthetic failure'
        assert 'ticket' not in paired(h=bad)[0]
        erase={k:detailed[0][k] for k in ('h','ticket','code','src','phase')}
        call('delete-task',401,key=env['TOKEN'],confirm=True,tid='',**erase)
        call('delete-task',400,confirm=False,tid='',**erase)
        assert call('delete-task',confirm=True,tid='',**erase)['deleted']
        assert not paired(h=bad)
        assert call('live',status='failed')['total']==0
        call('delete-task',400,confirm=True,tid='',**erase)
        print('PASS admin-only single task deletion, stale and missing confirmation refused')
        print('PASS actual HTTP full-queue summary, legacy 100, pagination, log correlation, historical errors, redaction and auth')
        assert (Path(env['STATE'])/'panel.json').stat().st_mode&0o077==0
    finally:p.terminate();p.wait()
    p=launch()
    try:
        assert call()['values']['POLL']=='3' and call()['values']['WATCH_NORMAL_DIR']==str(normal)
        probe=json.dumps(dict(op='failureAuditPlan',key=key_text))+'\n'
        assert client.post(url+'/thunder',data=probe,timeout=4).ok
    finally:p.terminate();p.wait()
    print('PASS auth isolation, redaction, rejected updates, port rebind, DB migration, stale edits, single port, persistence')

    # Simulate upgrading a previous database with incomplete, bounded history.
    # All data stays under the temporary state root and no job is runnable.
    import sqlite3
    legacy=Path(tmp)/'legacy'
    legacy.mkdir(mode=0o700)
    env.update(STATE=str(legacy),PORT=str(free()))
    url='http://127.0.0.1:'+env['PORT']
    db=sqlite3.connect(legacy/'tasks.db')
    a,b,c,d='a'*40,'b'*64,'c'*40,'d'*64
    db.executescript("""
        CREATE TABLE tasks(h TEXT PRIMARY KEY,code TEXT,src TEXT,mode TEXT,phase TEXT,error TEXT);
        CREATE TABLE events(id INTEGER PRIMARY KEY,h TEXT,code TEXT,stamp INTEGER,level TEXT,detail TEXT);
    """)
    db.executemany("INSERT INTO tasks VALUES(?,'TEST-101','JavDB','new','done','')",[(a,),(b,)])
    db.executemany("INSERT INTO events(h,code,stamp,level,detail) VALUES(?,'TEST-101',?,'info',?)",
                   [(a,1700000002,'later'),(a,1700000000,'earliest')])
    db.commit()
    p=launch()
    try:
        def by_id(result):return {t['h']:t for t in result['tasks']}
        old=by_id(call())
        assert old[a]['created']==1700000000 and old[a]['createdEstimated'] is True
        assert old[b]['created'] is None and old[b]['createdEstimated'] is False
        before=int(time.time())
        with db:
            db.execute("INSERT INTO tasks VALUES(?,'TEST-101','LTX','new','skipped','')",(c,))
            db.execute("INSERT INTO tasks VALUES(?,'TEST-102','JavDB','inbox','done','')",(d,))
            db.executemany("INSERT INTO events(h,code,stamp,level,detail) VALUES(?,'TEST-101',?,'info',?)",
                           [(c,before,'log-'+str(i)) for i in range(101)])
        live=call('live',opened=[a,c])
        rows=by_id(live)
        for key in (c,d):
            assert before<=rows[key]['created']<=int(time.time()) and rows[key]['createdEstimated'] is False
        assert not live['events'] and 'events' not in rows[b]
        assert [e['detail'] for e in rows[a]['events']]==['earliest','later']
        assert [e['detail'] for e in rows[c]['events']]==['log-'+str(i) for i in range(100,0,-1)]
        assert call('live',h=a)['events']==rows[a]['events']
        assert len(call('live',opened=[],showAll=True)['events'])==100
        assert list(by_id(call('live',search='TEST-102',opened=[a,d])))==[d]
        assert by_id(call('live',opened=[d]))[d]['events']==[]
        for bad in (a,[c]*21,[[b]],['']):
            call('live',400,opened=bad)
        with db:
            db.execute('DELETE FROM events')
            db.execute("INSERT INTO events(h,code,stamp,level,detail) VALUES(?,'TEST-101',?,'info','new log')",(b,before))
            # Explicit re-submission after cancellation is a fresh trigger.
            db.execute("UPDATE tasks SET phase='cancelled' WHERE h=?",(a,))
            db.execute("UPDATE tasks SET phase='skipped' WHERE h=?",(a,))
            # Re-checking a skipped job is a retry of the existing task.
            db.execute("UPDATE tasks SET phase='done' WHERE h=?",(c,))
        after=by_id(call('live',opened=[]))
        assert after[a]['created']>=before and not after[a]['createdEstimated']
        assert after[c]['created']==rows[c]['created']
        from thunder import EMPTY_ED2K,EMPTY_MAGNET
        first,second,part='1'*40,'2'*40,'3'*40
        with db:
            for i,h in enumerate((first,second,part),1):
                msg=EMPTY_ED2K if i==1 else EMPTY_MAGNET
                db.execute("INSERT INTO tasks VALUES(?,?,'LTX','new','waiting',?)",(h,'TEST-20'+str(i),msg))
                db.execute("INSERT INTO thunder_jobs(h,nonce,tid,detail) VALUES(?,?,?,?)",(h,h[:32],str(i),msg))
                db.execute("INSERT INTO thunder_source(h,uri) VALUES(?,?)",(h,'ed2k://test' if i==1 else None))
                db.execute("INSERT INTO thunder_space(h,estimate,received) VALUES(?,123456,?)",(h,int(i==3)))
                db.execute("INSERT INTO page_metadata VALUES(?,?,'{}')",(h,'TEST-20'+str(i)))
                db.execute("INSERT INTO ltx_subtitles VALUES(?,'https://example.invalid/test.srt')",(h,))
        result=call('live',opened=[],onlyEmpty=True)
        assert result['emptyCount']==2 and set(by_id(result))=={first,second}
        assert set(by_id(call('live',onlyEmpty=True,status='failed',search='TEST-201')))=={first}
        assert by_id(result)[first]['emptyId']=='1'
        assert by_id(result)[first]['sizeBytes']==123456 and by_id(result)[first]['resourceKind']=='ED2K'
        assert by_id(result)[second]['sizeKind']=='estimate'
        items=[dict(h=first,code='TEST-201',tid='1'),dict(h=second,code='TEST-202',tid='2')]
        call('resolve-empty',400,action='delete',items=[items[0],dict(items[1],tid='old')])
        assert call('live',onlyEmpty=True)['total']==2
        assert db.execute('SELECT count(*) FROM thunder_retired_claims').fetchone()[0]==0
        call('resolve-empty',400,action='replace',items=[dict(items[0],link='magnet:?xt=urn:btih:'+first)])
        call('resolve-empty',400,action='replace',items=[dict(items[0],link='ed2k://|file|TEST-999.mp4|9999|'+'a'*32+'|/')])
        assert call('resolve-empty',action='delete',items=items[1:])['changed']==1
        assert not db.execute('SELECT 1 FROM tasks WHERE h=?',(second,)).fetchone()
        old=db.execute('SELECT tid,received,reason FROM thunder_retired_claims WHERE h=?',(second,)).fetchone()
        assert tuple(old)==('2',0,'delete-bridge-record')
        assert db.execute('SELECT count(*) FROM thunder_deletions').fetchone()[0]==1
        assert tuple(db.execute('SELECT tid,code,state FROM thunder_deletions').fetchone())==('2','TEST-202','pending')
        assert call('live')['deletions'][0]['state']=='pending'
        prior=db.execute('SELECT ticket FROM task_identity WHERE h=?',(first,)).fetchone()[0]
        new='4'*40
        assert call('resolve-empty',action='replace',items=[dict(items[0],link='magnet:?xt=urn:btih:'+new)])['changed']==1
        assert not db.execute('SELECT 1 FROM task_identity WHERE h=?',(first,)).fetchone()
        assert db.execute('SELECT ticket FROM task_identity WHERE h=?',(new,)).fetchone()[0]!=prior
        old=db.execute('SELECT nonce,tid,received,reason FROM thunder_retired_claims WHERE h=?',(first,)).fetchone()
        assert tuple(old)==(first[:32],'1',0,'replace-link')
        assert db.execute('SELECT count(*) FROM thunder_deletions').fetchone()[0]==1
        assert db.execute('SELECT h FROM thunder_link_history WHERE code=?',('TEST-201',)).fetchone()[0]==first
        summary=client.post(url+'/tasks',json={'view':'failure-audit'},headers={'Authorization':'Bearer '+env['TOKEN']})
        assert summary.ok and summary.json()['tracked']['retired']==2 and 'TEST-201' not in summary.text and first not in summary.text
        assert client.post(url+'/tasks',json={'view':'failure-audit'}).status_code==401

        for table in ('ltx_subtitles','page_metadata','task_times','tasks','thunder_jobs'):
            assert db.execute('SELECT 1 FROM '+table+' WHERE h=?',(new,)).fetchone()
            assert not db.execute('SELECT 1 FROM '+table+' WHERE h IN (?,?)',(first,second)).fetchone()
        assert call('live',onlyEmpty=True)['total']==0
        print('PASS zero-byte filter, stale batch rollback, link validation, replacement, metadata and deletion')
        print('PASS legacy task times, exact creation, re-submission and independent inline logs by ID')
    finally:
        db.close()
        p.terminate();p.wait()
    p=launch()
    try:
        rows=by_id(call('live',opened=[]))
        assert rows[b]['created'] is None and rows[a]['created']==after[a]['created']
        print('PASS restart keeps missing times unknown despite later logs')
    finally:p.terminate();p.wait()

    # Reuse the isolated, migrated database after the scheduler has stopped.
    from contextlib import closing
    from types import SimpleNamespace
    from thunder import Thunder
    import panel
    with closing(sqlite3.connect(legacy/'tasks.db')) as db:
        db.row_factory=sqlite3.Row
        cfg=dict(SLOW_REQUEUE='yes',SLOW_MINUTES='3',HIGH_PROGRESS_PCT='90',HIGH_PROGRESS_MINUTES='30')
        app=SimpleNamespace(db=db,state=legacy,progress={},storage=lambda:([],{}))
        app.thunder=Thunder(app,cfg)
        h='9'*40
        db.execute("INSERT INTO tasks VALUES(?,'TEST-909','JavDB','new','queued','')",(h,))
        db.execute("INSERT INTO thunder_yields(h,state,moves) VALUES(?,'moved',3)",(h,))
        def snapshot():return panel.live(app,cfg,search='TEST-909',opened=[])['tasks'][0]
        row=snapshot()
        assert (row['moves'],row['slowMinutes'])==(3,3) and 'retryMinutes' not in row
        db.execute("UPDATE tasks SET phase='waiting' WHERE h=?",(h,))
        sample=app.thunder.samples[h]=dict(identity=('n','t',app.thunder.slow_policy()),moves=3,
            seen=time.monotonic(),at=100,start=10,rate=0,total=100,last=0)
        row=snapshot()
        assert row['slowMinutes']==3 and 'retryMinutes' not in row
        sample.update(last=60,guarding=True,rate=32768)
        row=snapshot()
        assert row['preserveProgress'] and not {'slowMinutes','retryMinutes','protectedMinutes'}.intersection(row)
        sample.update(last=91)
        row=snapshot()
        assert row['preserveProgress'] and not {'slowMinutes','retryMinutes','protectedMinutes'}.intersection(row)
        sample['seen']-=60
        row=snapshot()
        assert row['moves']==3 and not {'slowMinutes','guarding','slowSeconds'}.intersection(row)
        db.execute("UPDATE tasks SET phase='done' WHERE h=?",(h,))
        assert 'moves' not in snapshot()
        print('PASS queued and active slow limits, sustained progress, high progress and stale samples')
        app.thunder.key=key_text
        app.thunder.assign(h)
        db.execute("UPDATE tasks SET phase='queued' WHERE h=?",(h,))
        assert snapshot()['stageLabel']=='排队中' and snapshot()['canSwitch']
        db.execute("UPDATE tasks SET phase='waiting' WHERE h=?",(h,))
        assert snapshot()['stageLabel']=='助手离线'
        app.thunder.last=time.monotonic()
        assert snapshot()['stageLabel']=='等待接单'
        db.execute("INSERT INTO thunder_offers SELECT h,nonce FROM thunder_jobs WHERE h=?",(h,))
        assert not snapshot()['canSwitch']
        db.execute("UPDATE thunder_jobs SET tid='77',detail='迅雷已接单，等待开始下载' WHERE h=?",(h,))
        assert snapshot()['stageLabel']=='已接单' and not snapshot()['canSwitch']
        app.thunder.switch_agent=time.monotonic()
        assert snapshot()['canSwitch']
        db.execute("UPDATE thunder_jobs SET detail='迅雷下载中' WHERE h=?",(h,))
        assert snapshot()['stageLabel']=='下载中'
        app.running_h=h
        assert not snapshot()['canSwitch']
        app.running_h=None
        db.execute("UPDATE thunder_jobs SET detail='迅雷已暂停，保留下载进度' WHERE h=?",(h,))
        assert snapshot()['stageLabel']=='已暂停'
        db.execute("UPDATE thunder_space SET finished=1 WHERE h=?",(h,))
        assert snapshot()['stageLabel']=='等待写入' and not snapshot()['canSwitch']
        db.execute("UPDATE thunder_jobs SET files='[]' WHERE h=?",(h,))
        assert snapshot()['stageLabel']=='顺序写入'
        db.execute("UPDATE thunder_jobs SET ready=1 WHERE h=?",(h,))
        assert snapshot()['stageLabel']=='等待刮削'
        for phase,status in [('waiting','active'),('indexing','active'),('cleanup','active'),('deferred','queued')]:
            db.execute('UPDATE tasks SET phase=? WHERE h=?',(phase,h))
            assert panel.live(app,cfg,search='TEST-909',status=status)['total']==1
        assert not any(name.startswith('_') for name in snapshot())
        print('PASS live stage labels, global buckets, status filtering and link eligibility')
