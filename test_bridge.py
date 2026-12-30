"""Linux integration test: no NAS, torrents, or real media."""
from bridge import *
from tempfile import TemporaryDirectory
from unittest.mock import patch
from PIL import Image
import scrape_cli as cli

class Fake(BaseHTTPRequestHandler):
    notifications=[]
    items=[]
    fail=False
    refresh=[]
    scoped=[]
    segments={'771':[dict(Id='a',Name='scene',StartMs=1000,EndMs=2300,Order=1),
                     dict(Id='b',Name='copy',StartMs=1000,EndMs=2300,Order=2)]}
    def log_message(self,*a): pass
    def do_GET(self):
        p=urlsplit(self.path)
        q=parse_qs(p.query)
        data=self.rfile.read(int(self.headers.get('Content-Length',0)))
        if p.path=='/Library/VirtualFolders':result=[{'Locations':getattr(self,'roots',['/movies'])}]
        elif p.path.startswith('/SegmentLoop/'):
            ident=p.path.split('/')[-1]
            if data:
                payload=json.loads(data)
                assert payload['ExpectedRevision']=='v1' and payload['ItemId']==ident
                self.segments[ident]=payload['Segments']
            result=dict(Revision='v1',Segments=self.segments.get(ident,[]))
        elif p.path=='/Items':
            assert self.headers['X-Emby-Token']=='fake'
            i=int(q.get('StartIndex',['0'])[0])
            result=dict(Items=self.items if "SearchTerm" in q else self.items[i:i+1],TotalRecordCount=len(self.items))
            if q.get('Ids')==['998']:
                result=dict(Items=[dict(Id='998',Type='Folder',Path=str(Path(self.items[0]['Path']).parent))])
        elif p.path=='/Items/998/Refresh':
            assert q['Recursive']==['true'] and q['ReplaceAllMetadata']==['false']
            self.scoped.append(True)
            result=''
        elif p.path=='/Items/1234/Refresh':
            assert q['Recursive']==['false'] and q['ReplaceAllMetadata']==['false']
            self.refresh.append(True)
            result=''
        elif p.path.endswith('/Updated'):
            if self.fail:return self.send_error(503)
            self.notifications.append(json.loads(data))
            result=''
        else:return self.send_error(404)
        self.send_response(200)
        self.end_headers()
        self.wfile.write((result if isinstance(result,str) else json.dumps(result)).encode())
    do_POST=do_GET

def serve(handler):
    s=HTTPServer(('127.0.0.1',0),handler)
    Thread(target=s.serve_forever,daemon=True).start()
    return s,'http://127.0.0.1:'+str(s.server_port)

def offline(cmd,**kw):
    with patch.object(sys,'argv',cmd[1:]),patch.dict(env,kw['env']), \
         patch.object(cli.JavDBClient,'scrape',lambda s,c:cli.Movie(code=c,title='Test')), \
         patch.object(cli.JavDBClient,'download',lambda s,u,p:Image.new('RGB',(600,400),'white').save(p,'JPEG')):
        return subprocess.CompletedProcess(cmd,cli.main())

with TemporaryDirectory() as d:
    for k in ('STATE','SSD','STAGE','LIBRARY','SCRATCH'):
        path=Path(d)/k
        path.mkdir()
        env[k]=str(path)
    mock,url=serve(Fake)
    env.update(EMBY=url,EMBY_FOLDER_ID='1234',EMBY_KEY='fake',JAVDB_COOKIE='session=fake',
        ALLOW_SHARED_DEVICE='yes',SSD_RESERVE_GIB='0',RESERVE_GIB='0',EMBY_LIBRARY='/movies',
        TOKEN='x'*32)
    api,base=serve(API)
    b=api.app=Bridge()
    b.thunder.key='k'*64
    b.thunder.online=lambda:True
    def claim(h):
        b.db.execute("UPDATE thunder_jobs SET tid='42' WHERE h=?",(h,))
    def ready(h):
        b.db.execute("UPDATE thunder_jobs SET files=?,ready=1 WHERE h=?",(json.dumps([dict(name='movie.mp4',size=4096,progress=1)]),h))
    def acknowledge(h):
        b.cycle()
        assert b.db.execute('select authorized from thunder_source where h=?',(h,)).fetchone()[0]
        b.db.execute('update thunder_source set ack=1 where h=?',(h,))
        b.cycle()
        assert not (b.thunder.folder(h)).exists() or not list((b.thunder.folder(h)).iterdir())

    # Byte fixtures are not playable media; exercise cross-device behavior by default.
    probe=patch('bridge.resolution',return_value=(1920,1080))
    pixels=probe.start()
    for name,expected in [('FC2-PPV-3237815','FC2-3237815'),('FC2-3237815','FC2-3237815'),('406FTHT-052','406FTHT-052'),('club00593','CLUB-593'),('www.98T.la@IPX-002_restored_wm','IPX-002'),('ABC-123-CD1',None),('ABC-123 DEF-123',None),('2026-01-01',None)]:
        assert filename_code(name)==expected,name
        if expected:assert cli.normalized_code(expected)==expected
    assert cli.normalized_code('FC2-PPV-3237815')=='FC2-3237815'
    for shown,expected in [('FC2-PPV-3237815','FC2-3237815'),('406FTHT-052','406FTHT-052'),('CLUB-593','CLUB-593')]:
        page='<h1>Test</h1><div class="panel-block"><strong>番號:</strong>'+shown+'</div><img class="video-cover" src="/cover.jpg">'
        assert cli.parse_detail(page,'https://example.invalid/v/fixture',expected).code==expected
    from types import SimpleNamespace
    client=cli.JavDBClient('https://javdb.com','',5,0,0)
    for requested,shown in [('MIAB-317','MIAB-317'),('FC2-3237815','FC2-PPV-3237815')]:
        html=f'<a href="/v/wrong"><div class="video-title"><strong>{shown}0</strong> {requested}</div></a><a href="/v/right"><span>中字可播放</span><div class="video-title"><strong>{shown}</strong> Test</div></a>'
        with patch.object(client,'get',return_value=SimpleNamespace(text=html,url='https://javdb.com/search')):
            assert client.find_detail_url(requested)=='https://javdb.com/v/right'
    print('PASS JavDB badge before title, numeric prefix collision and FC2 alias')
    named=Path(d)/'TEST-099 Example title.mp4'
    side=named.with_suffix('.nfo')
    assert not b.titled_original(named,'TEST-099')
    side.write_text('<movie><id>TEST-099</id><num>TEST-098</num></movie>')
    assert not b.titled_original(named,'TEST-099')
    side.write_text('<movie><id>TEST-099</id><num>TEST-099</num></movie>')
    assert b.titled_original(named,'TEST-099')
    print('PASS descriptive original requires matching filename, id and num')
    assert panel.cookie_header('Set-Cookie: sid=a=b; Path=/; Secure; HttpOnly; SameSite=Lax')=='sid=a=b'
    assert panel.cookie_header('Cookie: a=b; c=d')=='a=b; c=d'
    for invalid in ['not-cookie','a=','a=1; a=2','k=a b','a=1\nBad: b']:
        try:panel.cookie_header(invalid)
        except ValueError:pass
        else:raise AssertionError('invalid cookie accepted')
    for http,html,expected in [(200,'<a href="/logout">','valid'),(200,'<a href="/login">','invalid'),(403,'','unknown'),(200,'challenge','unknown')]:
        with patch.object(requests.Session,'get',return_value=SimpleNamespace(status_code=http,text=html)) as get:
            assert b.check_login('sid=test')[0]==expected
            assert get.call_args.kwargs['allow_redirects']==False
    print('PASS cookie parser and login indicators distinguish invalid from unavailable')
    print('PASS special codes, filename ambiguity and scraper normalization')
    subs=b.subtitle_map(['ABC-123.mp4','abc_123 [简体].srt','ABC-123.idx','ABC-123.sub'],'ABC-123-LTX')
    assert [n for n,_ in subs]==['ABC-123-LTX.zh-Hans.srt','ABC-123-LTX.idx','ABC-123-LTX.sub']
    for bad in [['ABC-123.idx'],['ABC-123.sub'],['XYZ-222.srt'],['ABC-123.zh.srt','zh.srt']]:
        try:b.subtitle_map(['ABC-123.mp4']+bad,'ABC-123-LTX')
        except Stop:pass
        else:raise AssertionError(bad)
    print('PASS subtitle pair, normalized names and collision guards')
    real_move=b.try_move
    b.try_move=lambda *args:False
    first=Fake.segments['771'][0]
    for snapshot in [dict(Segments=[]),dict(Revision='v'),dict(Revision='v',Segments=[first,first]),
                     dict(Revision='v',Segments=[dict(first,EndMs=0)])]:
        try:b.checked_clips(snapshot)
        except Stop:pass
        else:raise AssertionError('invalid snapshot accepted')
    print('PASS invalid revision, duplicate ID and invalid time rejected')
    b.next_probe=time.time()+3600
    def post(route,**p):
        r=requests.post(base+'/'+route,json=p,headers={'Authorization':'Bearer '+env['TOKEN']},timeout=5)
        assert r.ok,r.text
        return r.json()
    assert requests.post(base+'/tasks',json={}).status_code==401
    c='TEST-101'
    a,z='a'*40,'b'*40
    Fake.items=[dict(Id='1',Name='TEST-1010'),dict(Id='2',Name='test_101')]
    assert [i['id'] for i in b.matches(c)]==['2']
    with patch.object(b,'catalog',side_effect=AssertionError('full scan on status')):
        assert post('status',code=c)==dict(count=1,versions=['普通版'],ltx=False)
        assert post('status',code=c,refresh=True)['count']==1
        assert not post('status',code='YMDD-504')['count']
    print('PASS status and refresh bypass catalog; dedup search hits and reject longer codes')
    # The scraper mirrors genre names to tags even for an ordinary release.
    Fake.items[1].update(Genres=['LTX破解'],Tags=['LTX破解'])
    assert post('status',code=c)==dict(count=1,versions=['普通版'],ltx=False)
    assert b.matches(c)[0]['ltx'] is False
    Fake.items[1].update(Tags=None,TagItems=[dict(Name='LTX破解')])
    assert not post('status',code=c)['ltx']
    Fake.items[1]['TagItems'].append(dict(Name='LTX',Id=30421))
    assert post('status',code=c)['ltx']
    assert b.matches(c)[0]['ltx']
    Fake.items[1].pop('TagItems')
    Fake.items[1]['Tags']=['LTX破解','LTX']
    assert post('status',code=c)['ltx']
    Fake.items[1].update(Tags=['LTX破解'],Genres=[])
    assert post('status',code=c)['ltx']  # unconfirmed tag: keep the overwrite guard
    Fake.items[1].update(Tags=[],MediaSources=[dict(Name='普通版'),dict(Name='TEST-101-LTX')])
    assert set(post('status',code=c)['versions'])=={'普通版','LTX'}
    Fake.items[1]['MediaSources']=[]
    print('PASS metadata availability genre vs explicit LTX version and mixed sources')
    Fake.items[1]['Path']='/films/TEST-101-LTX/movie.mp4'
    assert post('status',code=c,refresh=True)['ltx']
    Fake.items.pop()
    assert not post('status',code=c,refresh=True)['count']
    def job(h,src='JavDB',mode='new'):
        return post('add',code=c,src=src,mode=mode,magnet='magnet:?xt=urn:btih:'+h)
    with patch.object(b,'catalog',side_effect=AssertionError('full scan on submit')):
        assert job(a)==job(a) or len(post('tasks'))==1
    def finish(h):
        claim(h)
        b.cycle()
        assert b.thunder.row(h),post("tasks")
        folder=b.thunder.folder(h)
        folder.mkdir(parents=True)
        (folder/'movie.mp4').write_bytes(h[0].encode()*4096)
        ready(h)
        with patch.object(subprocess,'run',offline):
            b.cycle()
    Fake.fail=True
    finish(a)
    t=post('tasks')[0]
    assert t['phase']=='notify' and '503' in t['error'],t
    dest=b.lib/c
    video=dest/(c+'.mp4')
    m=video.stat().st_mtime_ns
    Fake.fail=False
    post('retry',h=a)
    b.cycle()
    Fake.items=[dict(Id='77',Name=c,Path=str(video),MediaSources=[dict(Path=str(video),Size=4096)])]
    b.cycle()
    acknowledge(a)
    Fake.items=[]
    assert post('tasks')[0]['phase']=='done' and video.stat().st_mtime_ns==m
    assert not job(z,'LTX')['upgrade']
    env['LTX_REPLACE']='no'
    try:b.enqueue(dict(code=c,src='LTX',mode='upgrade',magnet='magnet:?xt=urn:btih:'+z))
    except Stop:pass
    else:raise AssertionError('unindexed upgrade accepted')
    Fake.roots=[str(b.lib)]
    Fake.items=[dict(Id='77',Name=c,Path=str(video),MediaSources=[dict(Path=str(video))])]
    assert job(z,'LTX','upgrade')['phase']=='skipped'
    env['LTX_REPLACE']='yes'
    assert b.recheck(z)
    (dest/'TEST-101.zh-Hans.srt').write_bytes(b'original subtitles')
    suburl='https://www.subtitlecat.com/subs/402/TEST-101-zh-CN.srt'
    b.db.execute('INSERT INTO ltx_subtitles VALUES(?,?)',(z,suburl))
    with patch('bridge.fetch_srt',return_value=b'other subtitles') as fetch,patch('bridge.duration',side_effect=[900,1000]):
        finish(z)
    fetch.assert_called_once_with(suburl,c)
    assert b.db.execute("select 1 from events where h=? and detail like '版本时长不同%'",(z,)).fetchone()
    b.cycle()
    assert post('tasks')[0]['phase']=='indexing',post('tasks')
    assert (b.thunder.folder(z)).exists()
    assert not video.exists()
    assert (dest/'TEST-101-LTX.mp4').read_bytes()==b'b'*4096
    assert not b.library_warning
    assert not b.verify_item(z)['indexed']
    def indexed(item,code,path,size):
        return dict(Id=item,Name=code,Path=str(path),MediaSources=[dict(Path=str(path),Size=size)])
    backup=b.lib.parent/('.bridge-backup-'+z)
    Fake.items=[]
    Fake.items.append(indexed('78',c,dest/'TEST-101-LTX.mp4',1))
    b.cycle()
    assert (backup/video.name).read_bytes()==b'a'*4096
    b.db.execute('UPDATE index_wait SET due=0 WHERE h=?',(z,))
    count_before=len(Fake.notifications)
    b.cycle()
    assert len(Fake.notifications)==count_before and b.verify_item(z)['present']
    b.db.execute('UPDATE index_wait SET tries=3,due=? WHERE h=?',(int(time.time())+300,z))
    Fake.items[-1]['MediaSources'][0]['Size']=4096
    b.db.execute("INSERT INTO thunder_merges VALUES(?,?,?,?)",(z,'{}','test',900.0))
    assert not b.verify_item(z)['indexed']
    Fake.items[-1]['MediaSources'][0]['RunTimeTicks']=450*10000000
    assert not b.verify_item(z)['indexed']
    Fake.items[-1]['MediaSources'][0]['RunTimeTicks']=900*10000000
    assert b.verify_item(z)['indexed']
    b.db.execute("DELETE FROM thunder_merges WHERE h=?",(z,))
    print('PASS split cleanup requires complete Emby duration, not just size')
    assert b.verify_item(z)['id']=='78'
    b.cycle()
    assert not backup.exists()
    print('PASS no repeat scan for known path; prompt verification during notification backoff')
    assert (dest/'TEST-101-LTX.SubtitleCat.zh-Hans.srt').read_bytes()==b'other subtitles'
    assert (dest/'TEST-101-LTX.zh-Hans.srt').read_bytes()==b'original subtitles'
    env['LTX_REPLACE']='no'
    # Losing the index after the first check must still preserve the download.
    saved=Fake.items.pop()
    b.cycle()
    assert (b.thunder.folder(z)).exists() and post('tasks')[0]['phase']=='cleanup'
    Fake.items.append(saved)
    b.cycle()
    acknowledge(z)
    assert post('tasks')[0]['phase']=='done'
    Fake.items.pop()
    for file in ['poster.jpg','thumb.jpg','fanart.jpg']:
        with Image.open(dest/file) as im:
            assert (im.getpixel((15,15))[0]<150)==(file!='fanart.jpg')
    assert len(Fake.notifications)==len(Fake.refresh)==2
    assert not b.upgradable(dest,c)
    assert infohash('magnet:?xt=urn:btih:'+'A'*32)=='0'*40
    for bad in ['../TEST-101','TEST/101','TEST-1;id']:
        try:code_of(bad)
        except Stop:continue
        raise AssertionError(bad)
    inbox=Path(d)/'inbox'
    folder=inbox/'sub'
    folder.mkdir(parents=True)
    env['WATCH_DIR']=str(inbox)
    env['WATCH_STABLE']='10'
    env['WATCH_INTERVAL']='10'
    movie=folder/'TEST-605-LTX.mkv'
    movie.write_bytes(b'video')
    (folder/'TEST-688.mp4.part').touch()
    (folder/'TEST-690.mp4').symlink_to(movie)
    (folder/'TEST-610-CD1.mp4').write_bytes(b'skip')
    b.scan()
    assert len(b.observed)==1
    movie.write_bytes(b'longer-video')
    b.scan()
    assert len(post('tasks'))==2
    b.observed={k:v-20 for k,v in b.observed.items()}
    with patch.object(subprocess,'run',offline),patch.object(b,'download',side_effect=AssertionError('VM')):
        b.cycle()
        b.scan()
    assert len(post('tasks'))==3,post('tasks')
    t=post('tasks')[0]
    assert (t['phase'],t['mode'],t['src'])==('indexing','inbox','LTX'),t
    published=b.lib/'TEST-605'/'TEST-605-LTX.mkv'
    assert published.read_bytes()==movie.read_bytes()
    subtitle=movie.with_suffix('.srt')
    subtitle.write_text('keep')
    b.cycle()
    assert movie.exists() and post('tasks')[0]['phase']=='indexing'
    Fake.items=[indexed('605','TEST-605','/movies/TEST-605/TEST-605-LTX.mkv',1)]
    b.cycle()
    assert movie.exists() and post('tasks')[0]['phase']=='indexing'
    media=Fake.items[0]['MediaSources'][0]
    media['Size']=movie.stat().st_size
    media['Path']='/movies/OTHER/TEST-605-LTX.mkv'
    b.cycle()
    assert movie.exists() and post('tasks')[0]['phase']=='indexing'
    media['Path']='/movies/TEST-605/TEST-605-LTX.mkv'
    with patch.object(b,'download',side_effect=AssertionError('VM')):
        b.cycle()
    assert not movie.exists() and published.read_bytes()==b'longer-video'
    assert post('tasks')[0]['phase']=='done' and subtitle.read_text()=='keep'
    assert (folder/'TEST-690.mp4').is_symlink() and (folder/'TEST-610-CD1.mp4').exists()
    Fake.items=[]
    nfo=b.lib/'TEST-605'/'movie.nfo'
    mark_ltx(nfo)
    tree=ElementTree.parse(nfo)
    assert tree.findtext('title').endswith('-LTX') and tree.findtext('title').count('-LTX')==1
    assert tree.findtext('id')=='TEST-605' and len(tree.findall("tag[.='LTX']"))==1
    print('PASS LTX suffix MP4/MKV, title, tag, ID preservation, index verification')
    assert not list(b.lib.glob('.bridge-new-*'))
    print('PASS watch stability, recursive scan, only verified source removed, LTX, partial/symlink/disc exclusion, dedup, no VM')
    # Public first; a missing session must not consume a download slot.
    env.pop('JAVDB_COOKIE',None)
    env['PANEL_KEY']='local-panel-test'
    h='e'*40
    post('add',code='TEST-602',src='JavDB',magnet='magnet:?xt=urn:btih:'+h)
    claim(h)
    b.cycle()
    ready(h)
    (b.thunder.folder(h)).mkdir()
    (b.thunder.folder(h)/'movie.mp4').write_bytes(b'v'*4096)
    def unavailable(cmd,**kw):
        assert 'JAVDB_COOKIE' not in kw['env']
        return subprocess.CompletedProcess(cmd,1,stderr=b'HTTP 401')
    with patch.object(subprocess,'run',unavailable):b.cycle()
    assert post('tasks')[0]['phase']=='deferred'
    assert b.db.execute('select due from deferred').fetchone()[0]>time.time()
    with patch.object(subprocess,'run',side_effect=AssertionError('early retry')):b.cycle()
    env.update(BIND='127.0.0.1',PORT='8765')
    metrics=panel.update(api,dict(revision=b.revision,changes={'JAVDB_COOKIE':'example=fake'}),env,Stop)
    assert metrics['scrape']['waiting']==1 and 'example=fake' not in str(metrics)
    calls=[]
    def auth(cmd,**kw):
        calls.append('JAVDB_COOKIE' in kw['env'])
        return offline(cmd,**kw) if calls[-1] else unavailable(cmd,**kw)
    b.next_probe=time.time()+3600
    with patch.object(subprocess,'run',auth):b.cycle()
    Fake.items=[indexed('602','TEST-602',b.lib/'TEST-602/TEST-602.mp4',4096)]
    b.cycle()
    acknowledge(h)
    assert calls==[False,True] and post('tasks')[0]['phase']=='done',post('tasks')[0]
    with patch.object(subprocess,'run',side_effect=AssertionError('cache miss')):
        assert (b.scrape(dict(h='f'*40,code='TEST-602',src='JavDB'))/'movie.nfo').exists()
    assert b.cache_hits==1
    assert not b.db.execute('SELECT * FROM deferred').fetchall()
    print('PASS public first, wait, backoff, cookie update, resume, no secret echo, cache hit')
    prior=Path(d)/'disk1'/'JAV'/'TEST-771 [中文字幕]'
    prior.mkdir(parents=True)
    ordinary=prior/'TEST-771 [中文字幕].mp4'
    ordinary.write_bytes(b'ordinary')
    Fake.roots=[str(b.lib),str(prior.parent)]
    Fake.items=[dict(Id='771',ParentId='998',Name='TEST-771',Path=str(ordinary),MediaSources=[dict(Path=str(ordinary))])]
    incoming=folder/'TEST-771.mkv'
    incoming.write_bytes(b'ltx')
    def scan_now():
        b.scan()
        b.observed={k:v-20 for k,v in b.observed.items()}
        b.scan()
    scan_now()
    b.cycle()
    assert post('tasks')[0]['phase']=='skipped' and ordinary.read_bytes()==b'ordinary' and incoming.exists()
    retry=requests.post(base+'/settings/retry',json={'h':post('tasks')[0]['h']},headers={'Authorization':'Bearer '+env['PANEL_KEY']},timeout=5)
    assert retry.json()['retried']==1 and post('tasks')[0]['phase']=='local'
    assert post('tasks')[0]['src']=='JavDB'
    b.cycle()
    auth={'Authorization':'Bearer '+env['PANEL_KEY']}
    h=post('tasks')[0]['h']
    assert requests.post(base+'/settings/live',headers={'Authorization':'Bearer '+env['TOKEN']},json={}).status_code==401
    assert requests.post(base+'/settings/import-ltx',headers=auth,json={'h':h}).json()['retried']
    assert post('tasks')[0]['src']=='LTX'
    b.cycle()
    assert post('tasks')[0]['phase']=='skipped'
    assert panel.current(env)['LTX_REPLACE']=='no'
    panel.update(api,dict(revision=b.revision,changes={'LTX_REPLACE':'yes'}),env,Stop)
    Fake.items[0]['MediaSources'].append(dict(Path='other'))
    try:b.ordinary('TEST-771',b.matches('TEST-771'))
    except Stop:pass
    else:raise AssertionError('multi version')
    Fake.items[0]['MediaSources'].pop()
    assert post('tasks')[0]['phase']=='local'
    entered=Event()
    resume=Event()
    def hold(cmd,**kw):
        entered.set()
        assert resume.wait(10)
        return offline(cmd,**kw)
    def work():
        with b.apply_lock:b.cycle()
    with patch.object(subprocess,'run',hold),patch.object(b,'download',side_effect=AssertionError('VM')):
        worker=Thread(target=work)
        worker.start()
        assert entered.wait(5)
        try:
            for _ in range(3):
                snapshot=requests.post(base+'/settings/live',headers=auth,json={'h':h},timeout=2).json()
                assert '刮削' in snapshot['tasks'][0]['progress']['detail']
                assert snapshot['events'] and all(x['code']=='TEST-771' for x in snapshot['events'])
                assert 'example=fake' not in str(snapshot)
                assert requests.post(base+'/settings/read',headers=auth,json={},timeout=2).ok
        finally:resume.set();worker.join(10)
    assert not worker.is_alive()
    print('PASS admin log isolation, suffixless LTX reclassification and reload during active scraper')
    task=post('tasks')[0]
    assert task['phase']=='indexing',task
    assert (prior/'TEST-771-LTX.mkv').read_bytes()==incoming.read_bytes()
    assert (prior.parent.parent/('.bridge-backup-'+task['h'])/ordinary.name).read_bytes()==b'ordinary'
    assert not (b.lib/'TEST-771').exists()
    assert Fake.scoped==[True]
    assert Fake.notifications[-1]['Updates']==[dict(Path=str(prior),UpdateType='Modified')]
    backup=prior.parent.parent/('.bridge-backup-'+task['h'])
    b.cycle()
    assert backup.exists()
    Fake.items=[indexed('871','TEST-771',prior/'TEST-771-LTX.mkv',3)]
    Fake.items[0]['RunTimeTicks']=50000000
    # A target edit is a real conflict. The source itself may have repeated time ranges.
    Fake.segments['871']=[dict(Fake.segments['771'][0],Id='local')]
    b.cycle()
    assert '片段有冲突' in post('tasks')[0]['error'] and (backup/ordinary.name).exists()
    assert Fake.segments['871'][0]['Id']=='local'
    Fake.segments['871']=Fake.segments['771'][:1]
    post('retry',h=task['h'])
    unexpected=backup/'unexpected'
    unexpected.touch()
    b.cycle()
    assert post('tasks')[0]['error'] and (backup/ordinary.name).exists() and incoming.exists()
    assert Fake.segments['871']==Fake.segments['771']
    unexpected.unlink()
    post('retry',h=task['h'])
    b.cycle()
    assert not backup.exists() and not incoming.exists() and post('tasks')[0]['phase']=='done'
    assert (prior/'TEST-771-LTX.mkv').read_bytes()==b'ltx'
    assert len(Fake.segments['871'])==2
    print('PASS revision guarded segment migration and idempotent retry')
    print('PASS requeue skipped, stale Emby and unexpected file guard, verified retirement')
    qdir=prior.parent/'TEST-772'
    qdir.mkdir()
    qold=qdir/'TEST-772.mp4'
    qold.write_bytes(b'normal')
    (qdir/'TEST-772.nfo').write_text('<movie><id>TEST-772</id><title>TEST-772</title><plot>preserved</plot></movie>')
    for art in ART[1:]:Image.new('RGB',(640,440),'white').save(qdir/art)
    fan=(qdir/'fanart.jpg').read_bytes()
    Fake.items=[dict(Id='772',Name='TEST-772',Path=str(qold),MediaSources=[dict(Path=str(qold))])]
    def send772():
        return b.enqueue(dict(code='TEST-772',src='LTX',magnet='magnet:?xt=urn:btih:'+'7'*40))
    env['LTX_REPLACE']='no'
    assert send772()['phase']=='skipped'
    assert not b.thunder.row('7'*40)['tid']
    panel.update(api,dict(revision=b.revision,changes={'LTX_REPLACE':'yes'}),env,Stop)
    assert send772()['phase']=='queued'
    with patch.object(b,'scrape',side_effect=AssertionError('no scrape on upgrade')):
        finish('7'*40)
    assert ElementTree.parse(qdir/'movie.nfo').findtext('plot')=='preserved'
    assert fan==(qdir/'fanart.jpg').read_bytes()
    print('PASS existing sidecars reused without scraper, fanart unchanged')
    assert post('tasks')[0]['phase']=='indexing'
    Fake.items=[indexed('772','TEST-772',qdir/'TEST-772-LTX.mp4',4096)]
    b.cycle()
    acknowledge('7'*40)
    assert post('tasks')[0]['phase']=='done',post('tasks')[0]
    assert (qdir/'TEST-772-LTX.mp4').read_bytes()==b'7'*4096
    assert not qold.exists()
    print('PASS VM default skip before submission and LTX overwrite')
    # New ordinary imports must also wait for an exact Emby match, independent of VM settings.
    env.update(WATCH_LTX='no')
    def publish_ordinary(code,fail=False):
        scan_now()  # surface earlier duplicate arrivals before the next fixture
        Fake.items=[]
        source=folder/(code+'.MP4')
        source.write_bytes(b'input')
        scan_now()
        Fake.fail=fail
        with patch.object(subprocess,'run',offline):b.cycle()
        Fake.fail=False
        task=next(x for x in post('tasks') if x['code']==code)
        assert task['code']==code and source.exists(),task
        if fail:
            assert task['phase']=='notify' and '503' in task['error']
            post('retry',h=task['h'])
            with patch.object(b,'publish',side_effect=AssertionError('copied twice')):b.cycle()
        assert post('tasks')[0]['phase']=='indexing',post('tasks')[0]
        target=b.lib/code/(code+'.mp4')
        Fake.items=[indexed('901',code,'/movies/'+code+'/'+target.name,5)]
        return source,target,task['h']

    src,dst,jobid=publish_ordinary('TEST-801',True)
    with patch.object(os,'unlink',side_effect=PermissionError(13,'denied')):b.cycle()
    assert post('tasks')[0]['error'] and dst.read_bytes()==b'input'
    assert (folder/('.bridge-clean-'+jobid)).read_bytes()==b'input'
    src.write_bytes(b'new arrival')
    post('retry',h=jobid)
    with patch.object(b,'publish',side_effect=AssertionError('copied twice')):b.cycle()
    assert post('tasks')[0]['phase']=='done' and src.read_bytes()==b'new arrival' and dst.read_bytes()==b'input'
    assert not list(folder.glob('.bridge-clean-*'))
    print('PASS ordinary inbox, notification failure and cleanup retry without a second copy')

    src,dst,jobid=publish_ordinary('TEST-802')
    changed=folder/'replacement.part'
    changed.write_bytes(b'other')
    changed.replace(src)
    b.cycle()
    assert src.read_bytes()==b'other' and dst.read_bytes()==b'input'
    assert post('tasks')[0]['phase']=='done'
    src,dst,jobid=publish_ordinary('TEST-803')
    src.unlink()
    src.symlink_to(dst)
    b.cycle()
    assert src.is_symlink() and dst.read_bytes()==b'input'
    src,dst,jobid=publish_ordinary('TEST-804')
    src.unlink()
    b.cycle()
    assert post('tasks')[0]['phase']=='done' and dst.read_bytes()==b'input'
    src,dst,jobid=publish_ordinary('TEST-806')
    with patch('bridge.exchange',side_effect=PermissionError(13,'read-only')):b.cycle()
    assert src.read_bytes()==b'input' and '清理导入源文件失败' in post('tasks')[0]['error']
    post('retry',h=jobid)
    b.cycle()
    assert not src.exists() and dst.read_bytes()==b'input'
    src,dst,jobid=publish_ordinary('TEST-807')
    b.db.execute('DELETE FROM inbox_copies WHERE h=?',(jobid,))
    b.cycle()
    assert src.exists() and post('tasks')[0]['phase']=='done'
    src,dst,jobid=publish_ordinary('TEST-808')
    changed.write_bytes(b'other')
    def swap_at_claim(*args):
        if changed.exists():changed.replace(src)
        return exchange(*args)
    with patch('bridge.exchange',side_effect=swap_at_claim):
        b.cycle()
    assert src.read_bytes()==b'other' and dst.read_bytes()==b'input'
    print('PASS read-only directory, legacy task, rename race and replacement during cleanup retry')
    src,dst,jobid=publish_ordinary('TEST-809')
    blocker=folder/('.bridge-clean-'+jobid)
    blocker.write_bytes(b'unrelated')
    b.cycle()
    assert post('tasks')[0]['error'] and src.exists() and blocker.read_bytes()==b'unrelated'
    blocker.unlink()
    post('retry',h=jobid)
    b.cycle()
    assert not src.exists() and dst.read_bytes()==b'input'
    print('PASS cleanup collision preserves the unrelated file and source')
    src,dst,jobid=publish_ordinary('TEST-805')
    dst.write_bytes(b'other')
    b.cycle()
    assert src.read_bytes()==b'input' and post('tasks')[0]['error']
    print('PASS same-size replacement, symlink, missing source and changed library copy')
    folder=Path(d)/'move-inbox'
    folder.mkdir()
    env['WATCH_DIR']=str(folder)
    b.try_move=real_move
    assert all(uhd(*x) for x in [(3840,2160),(4096,1716),(2160,3840),(7680,4320)])
    assert not uhd(1920,1080) and not uhd(2560,1440)
    def run_local(code,content=b'file'):
        p=folder/(code+'.mp4')
        p.write_bytes(content)
        st=p.stat()
        scan_now()
        with patch.object(subprocess,'run',offline):b.cycle()
        return p,st,post('tasks')[0]
    Fake.items=[]
    pixels.return_value=(3840,2160)
    src,st,t=run_local('TEST-820')
    target=b.lib/'TEST-820'/'TEST-820.mp4'
    assert t['phase']=='indexing' and not src.exists() and os.path.samestat(st,target.stat()),t
    assert ElementTree.parse(target.parent/'movie.nfo').findtext('tag')=='4K'
    Fake.items=[indexed('820','TEST-820',target,4)]
    src.write_bytes(b'new arrival')
    b.cycle()
    assert src.read_bytes()==b'new arrival' and post('tasks')[0]['phase']=='done'
    print('PASS 4K tag and true same-filesystem move (same inode), new arrival preserved')
    pixels.side_effect=lambda path:(3840,2160) if path==target else (1920,1080)
    env['WATCH_LTX']='yes'
    src.unlink()
    src,st,t=run_local('TEST-820',b'ltx')
    alt=b.lib/'TEST-820 - LTX'/'TEST-820-LTX.mp4'
    assert t['phase']=='indexing' and alt.read_bytes()==b'ltx' and target.read_bytes()==b'file',t
    assert not b.replacement(t['h']) and os.path.samestat(st,alt.stat())
    assert [x.text for x in ElementTree.parse(alt.parent/'movie.nfo').findall('tag')]==['LTX']
    Fake.items.append(indexed('821','TEST-820',alt,3))
    b.cycle()
    assert post('tasks')[0]['phase']=='done' and target.exists()
    print('PASS existing UHD remains untouched, independent 1080p LTX, no leaked 4K tag')
    pixels.side_effect=None
    pixels.return_value=(1920,1080)
    assert b.protected(target,dict(Tags=['4K']))
    assert b.protected(target,dict(Tags=[],TagItems=[dict(Name='4K')]))
    print('PASS Emby TagItems for LTX and 4K; genre hints excluded')
    assert b.protected(target,dict(MediaStreams=[dict(Type='Video',Width=3840,Height=2160)]))
    pixels.return_value=None
    assert b.protected(target,{})
    pixels.return_value=(1920,1080)
    Fake.items=[]
    def fail_publish(a,z,*opts):
        if Path(a).is_dir():raise PermissionError('simulated publish failure')
        return exchange(a,z,*opts)
    with patch('bridge.exchange',side_effect=fail_publish):
        src,st,t=run_local('TEST-822')
    assert t['error'] and os.path.samestat(src.stat(),st) and src.read_bytes()==b'file',t
    post('retry',h=t['h'])
    b.cycle()
    assert post('tasks')[0]['phase']=='indexing' and not src.exists(),post('tasks')[0]
    Fake.items=[indexed('822','TEST-822','/movies/TEST-822/TEST-822-LTX.mp4',4)]
    b.cycle()
    assert post('tasks')[0]['phase']=='done'
    def exdev(a,z,*opts):
        if Path(a).parent==folder:raise OSError(errno.EXDEV,'cross-device rename')
        return exchange(a,z,*opts)
    Fake.items=[]
    with patch('bridge.exchange',side_effect=exdev),patch('fcntl.ioctl',side_effect=OSError(errno.EXDEV,'cross-device')):
        src,st,t=run_local('TEST-823')
    dest=b.lib/'TEST-823'/'TEST-823-LTX.mp4'
    assert t['phase']=='indexing' and src.exists() and not os.path.samestat(st,dest.stat()),t
    Fake.items=[indexed('823','TEST-823',dest,4)]
    b.cycle()
    assert not src.exists() and dest.read_bytes()==b'file'
    print('PASS interrupted publish restored source, retry, EXDEV sequential move and confirmed cleanup')
    Fake.items=[]
    env['WATCH_LTX']='yes'
    pixels.return_value=(4096,1716)
    def crash_before_publish(a,z,*opts):
        if Path(a).is_dir():raise KeyboardInterrupt()
        return exchange(a,z,*opts)
    with patch('bridge.exchange',side_effect=crash_before_publish):
        try:run_local('TEST-824')
        except KeyboardInterrupt:pass
        else:raise AssertionError('missed simulated crash')
    b.cycle()
    assert post('tasks')[0]['phase']=='indexing',post('tasks')[0]
    dest=b.lib/'TEST-824'/'TEST-824-LTX.mp4'
    tags=[x.text for x in ElementTree.parse(dest.parent/'movie.nfo').findall('tag')]
    assert set(tags)=={'4K','LTX'} and len(tags)==2 and dest.read_bytes()==b'file'
    Fake.items=[indexed('824','TEST-824',dest,4)]
    b.cycle()
    assert post('tasks')[0]['phase']=='done'
    print('PASS crash between moves, resumed publishing and independent LTX + 4K tags')
    pixels.return_value=(1920,1080)
    Fake.items=[indexed('820','TEST-820',target,4)]
    Fake.items[0]['Tags']=['4K']
    qhash='8'*40
    assert b.enqueue(dict(code='TEST-820',src='LTX',magnet='magnet:?xt=urn:btih:'+qhash))['phase']=='queued'
    b.cycle()
    assert b.separate(qhash) and not b.replacement(qhash)
    assert not b.thunder.row(qhash)['tid']
    b.db.execute("UPDATE tasks SET phase='cancelled' WHERE h=?",(qhash,))
    print('PASS VM cannot schedule destructive replacement of a 4K title')
    Fake.items=[]
    if Path('/dev/shm').stat().st_dev!=b.lib.stat().st_dev:
        with TemporaryDirectory(dir='/dev/shm') as cross:
            oldfolder=folder
            folder=Path(cross)
            env['WATCH_DIR']=cross
            src,st,t=run_local('TEST-825')
            dest=b.lib/'TEST-825'/'TEST-825-LTX.mp4'
            assert t['phase']=='indexing' and src.read_bytes()==dest.read_bytes()
            assert dest.stat().st_dev!=st.st_dev
            Fake.items=[indexed('825','TEST-825',dest,4)]
            b.cycle()
            assert not src.exists() and dest.read_bytes()==b'file'
            Fake.items=[]
            data=b'Q'*(4*1024**2)+b'last part'
            real_save=b.save_checkpoint
            def interrupted(*args):
                real_save(*args)
                raise KeyboardInterrupt()
            with patch('bridge.CHECKPOINT_BYTES',1024),patch.object(b,'save_checkpoint',side_effect=interrupted):
                try:run_local('TEST-839',data)
                except KeyboardInterrupt:pass
                else:raise AssertionError('missing checkpoint')
            task=post('tasks')[0]
            stage=b.lib/('.bridge-new-'+task['h'])
            part=stage/'.part'
            assert part.stat().st_size==4*1024**2
            with part.open('r+b') as f:f.write(b'!')
            b.cycle()
            assert '断点校验' in post('tasks')[0]['error']
            assert (folder/'TEST-839.mp4').read_bytes()==data
            with part.open('r+b') as f:
                f.write(b'Q')
                f.seek(0,2)
                f.write(b'XX')
            resume=b.resume
            def tamper(t,f,original,digest):
                offset=resume(t,f,original,digest)
                with part.open('r+b') as writer:writer.write(b'Z')
                return offset
            post('retry',h=task['h'])
            with patch.object(b,'resume',side_effect=tamper):b.cycle()
            assert post('tasks')[0]['error'] and not (b.lib/'TEST-839').exists()
            assert (folder/'TEST-839.mp4').read_bytes()==data
            with part.open('r+b') as f:f.write(b'Q')
            print('PASS post-checkpoint concurrent mutation blocks publish and preserves source')
            art=stage/'poster.jpg'
            art.write_bytes(b'x'*art.stat().st_size)
            post('retry',h=task['h'])
            b.cycle()
            dest=b.lib/'TEST-839'/'TEST-839-LTX.mp4'
            assert dest.read_bytes()==data and (dest.parent/'poster.jpg').read_bytes()[:2]==bytes([255,216])
            assert b.db.execute("select 1 from events where h=? and detail like '断点校验通过%'",(task['h'],)).fetchone()
            b.cycle()
            b.db.execute('UPDATE index_wait SET due=0 WHERE h=?',(task['h'],))
            n=len(Fake.notifications)
            b.cycle()
            assert len(Fake.notifications)==n+1
            b.cycle()
            assert len(Fake.notifications)==n+1
            b.db.execute('UPDATE index_wait SET started=0 WHERE h=?',(task['h'],))
            b.cycle()
            assert '超时' in post('tasks')[0]['error'] and (folder/'TEST-839.mp4').exists()
            Fake.items=[indexed('839','TEST-839',dest,len(data))]
            post('retry',h=task['h'])
            b.cycle()
            assert not (folder/'TEST-839.mp4').exists() and post('tasks')[0]['phase']=='done'
            print('PASS cross-device checkpoint corruption, resume, metadata repair, index backoff, timeout and retry')
            def admin(action,h):
                return requests.post(base+'/settings/'+action,headers=auth,json={'h':h},timeout=5)
            for suffix in ['840','841']:
                code='TEST-'+suffix
                Fake.items=[]
                with patch('bridge.CHECKPOINT_BYTES',1024),patch.object(b,'save_checkpoint',side_effect=interrupted):
                    try:run_local(code,data)
                    except KeyboardInterrupt:pass
                    else:raise AssertionError('missing checkpoint')
                h=post('tasks')[0]['h']
                part=b.lib/('.bridge-new-'+h)/'.part'
                with part.open('r+b') as f:f.write(b'!')
                b.cycle()
                b.storage_due=0
                assert b.storage()[1][h]==4*1024**2
                r=admin('cancel' if suffix=='840' else 'restart-copy',h)
                assert r.ok and not part.exists() and (folder/(code+'.mp4')).read_bytes()==data,r.text
                assert not b.db.execute('SELECT 1 FROM checkpoints WHERE h=?',(h,)).fetchone()
                if suffix=='841':
                    b.cycle()
                    dest=b.lib/code/(code+'-LTX.mp4')
                    assert dest.read_bytes()==data
                    Fake.items=[indexed(suffix,code,dest,len(data))]
                    b.cycle()
            print('PASS discard verified partial on cancel; explicit restart from scratch')
            folder=oldfolder
            env['WATCH_DIR']=str(folder)
            print('PASS real two-filesystem move /dev/shm -> /tmp')

    env['WATCH_LTX']='yes'
    (folder/'TEST-773.mp4').write_bytes(b'no suffix')
    scan_now()
    assert post('tasks')[0]['src']=='LTX' and post('tasks')[0]['code']=='TEST-773'
    from io import BytesIO
    class Art:
        status_code=200
        headers={'Content-Type':'image/jpeg'}
        def __init__(self,url,*args,**kw):self.url=url
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def iter_content(self,n):
            data=BytesIO()
            Image.new('RGB',(1800,1200) if 'wrong' in self.url else (1500,1000),'black' if 'wrong' in self.url else 'white').save(data,'JPEG')
            yield data.getvalue()
    art=Path(d)/'cover'
    client=cli.JavDBClient('https://javdb.com','',5,0,0)
    with patch.object(cli.requests,'get',Art),patch.object(client,'download',lambda url,p:Image.new('RGB',(800,533),'white').save(p,'JPEG')):
        cli.best_cover(client,cli.Movie(code='TEST-888',originals=['https://sample/hd','https://sample/wrong']),art)
    with Image.open(art) as selected:assert selected.size==(1500,1000)
    print('PASS prefer higher resolution, reject different image')
    Fake.items=[]
    h='9'*40
    post('add',code='TEST-990',src='JavDB',magnet='magnet:?xt=urn:btih:'+h)
    finish(h)
    b.cycle()
    assert (b.thunder.folder(h)).exists() and post('tasks')[0]['phase']=='indexing'
    movie=b.lib/'TEST-990/TEST-990.mp4'
    Fake.items=[indexed('990','TEST-990',movie,4096)]
    b.cycle()
    assert post('tasks')[0]['phase']=='cleanup'
    movie.write_bytes(b'X'*4096)
    b.cycle()
    assert (b.thunder.folder(h)).exists() and post('tasks')[0]['error']
    print('PASS VM ordinary cleanup waits for Emby; same-length changed library file blocks deletion')
    folder=Path(d)/'recover-inbox'
    folder.mkdir()
    env.update(WATCH_DIR=str(folder),WATCH_LTX='yes')
    b.try_move=real_move
    Fake.items=[]
    with patch('bridge.exchange',side_effect=crash_before_publish):
        try:run_local('TEST-826')
        except KeyboardInterrupt:pass
        else:raise AssertionError('expected simulated crash')
    Fake.items=[indexed('826','TEST-826','/movies/TEST-826/TEST-826-LTX.mp4',4)]
    b.cycle()
    assert (folder/'TEST-826.mp4').read_bytes()==b'file' and post('tasks')[0]['phase']=='skipped'
    print('PASS recover moved source before duplicate skip')
    left=Path(d)/'dual-left'
    right=Path(d)/'dual-right'
    left.mkdir();right.mkdir()
    env.update(WATCH_DIR=str(left),WATCH_NORMAL_DIR=str(right),WATCH_LTX='yes',LTX_REPLACE='no')
    (left/'TEST-845.mp4').write_bytes(b'ltx')
    (right/'TEST-845.mp4').write_bytes(b'4k')
    Fake.items=[]
    pixels.return_value=(1920,1080)
    scan_now()
    with patch.object(subprocess,'run',offline):b.cycle()
    out=b.lib/'TEST-845'/'TEST-845-LTX.mp4'
    Fake.items=[indexed('845','TEST-845',out,3)]
    b.cycle()
    pixels.return_value=(3840,2160)
    scan_now()
    with patch.object(subprocess,'run',offline):b.cycle()
    alt=b.lib/'TEST-845 - 4K'/'TEST-845.mp4'
    assert alt.read_bytes()==b'4k' and out.read_bytes()==b'ltx'
    Fake.items.append(indexed('846','TEST-845',alt,2))
    b.cycle()
    assert post('tasks')[0]['phase']=='done'
    assert [x.text for x in ElementTree.parse(alt.parent/'movie.nfo').findall('tag')]==['4K']
    print('PASS simultaneous dual roots, LTX first then 4K, replacement disabled')
    pixels.return_value=(1920,1080)
    normal=Path(d)/'ordinary'
    (normal/'sub').mkdir(parents=True)
    env.update(WATCH_NORMAL_DIR=str(normal),WATCH_LTX='yes')
    f=normal/'sub'/'TEST-827-LTX.mp4'
    f.write_bytes(b'file')
    st=f.stat()
    Fake.items=[]
    scan_now()
    assert post('tasks')[0]['src']=='JavDB'
    assert sum(t['code']=='TEST-826' for t in post('tasks'))==1
    assert '普通版' in b.watch_info and '原目录' in b.watch_info
    with patch.object(subprocess,'run',offline):b.cycle()
    out=b.lib/'TEST-827/TEST-827.mp4'
    assert not f.exists() and os.path.samestat(st,out.stat()),post('tasks')[:2]
    assert 'LTX' not in (out.parent/'movie.nfo').read_text()
    Fake.items=[indexed('827','TEST-827',out,4)]
    b.cycle()
    assert post('tasks')[0]['phase']=='done'
    env['WATCH_DIR']=''
    f=normal/'TEST-828.mp4'
    f.write_bytes(b'file')
    Fake.items=[indexed('828','TEST-828','/movies/TEST-828/TEST-828.mp4',4)]
    scan_now()
    b.cycle()
    task=post('tasks')[0]
    assert task['phase']=='skipped' and f.exists()
    assert not b.recheck(task['h'],True)
    assert post('tasks')[0]['src']=='JavDB'
    print('PASS dual inbox, normal-only, same-device move, duplicate and LTX recheck isolation')
    old=task['h']
    b.db.execute("UPDATE tasks SET src='LTX' WHERE h=?",(old,))
    assert b.recheck(old)==1 and post('tasks')[0]['src']=='JavDB'
    b.cycle()
    assert post('tasks')[0]['phase']=='skipped'
    r=requests.post(base+'/settings/keep-both',headers=auth,json={'h':old},timeout=5)
    assert r.ok,r.text
    with patch.object(subprocess,'run',offline):b.cycle()
    extra=b.lib/('TEST-828 - JavDB-'+old[:10])/'TEST-828.mp4'
    assert extra.read_bytes()==b'file'
    Fake.items=[indexed('8281','TEST-828',extra,4)]
    b.cycle()
    assert post('tasks')[0]['phase']=='done'
    print('PASS explicit independent import, original path untouched')
    Fake.items=[]
    b.db.execute("INSERT INTO tasks VALUES(?,?,?,'inbox','done','')",('e'*64,'TEST-829','JavDB'))
    b.db.execute("INSERT INTO tasks VALUES(?,?,?,'new','waiting','下载任务已被移除')",('5'*40,'TEST-829','JavDB'))
    (normal/'TEST-829.mp4').write_bytes(b'abcd')
    scan_now()
    assert post('tasks')[0]['code']=='TEST-829' and post('tasks')[0]['phase']=='local'
    assert requests.post(base+'/settings/resubmit',headers=auth,json={'h':'5'*40},timeout=5).status_code in (400,401,404)
    print('PASS reclassified root, historical done and missing VM do not block fresh import')
    with b.apply_lock:
        panel.update(api,dict(revision=b.revision,changes={'POLL':'37'}),env,Stop)
        assert env['POLL']=='37'
        try:panel.update(api,dict(revision=b.revision,changes={'WATCH_NORMAL_DIR':''}),env,Stop)
        except Stop:pass
        else:raise AssertionError('changed roots during write')
    print('PASS limited settings during writer lock')
    missing='6'*40
    b.db.execute("INSERT INTO tasks VALUES(?,?,?,'new','waiting','下载任务已被移除')",(missing,'TEST-998','JavDB'))
    assert requests.post(base+'/settings/resubmit',headers=auth,json={'h':missing},timeout=5).status_code in (400,401,404)
    assert not b.thunder.row(missing)
    probe.stop()
    api.shutdown();mock.shutdown()
    print('PASS auth, paging, exact match, dedup, multipart, CLI, poster, serial publish, notify retry without copy, atomic LTX exchange, backup, scoped VM cleanup, validation')

with TemporaryDirectory() as d:
    import io
    from unittest.mock import MagicMock
    root=Path(d)
    client=cli.JavDBClient('https://javdb.com','',1,0,0)
    response=MagicMock()
    response.__enter__.return_value=response
    response.headers={'Content-Type':'image/jpeg'}
    with patch.object(client,'get',return_value=response):
        for size,valid in [(276,True),(1,False),(0,False)]:
            buf=io.BytesIO()
            if size:Image.new('RGB',(size,size)).save(buf,'JPEG')
            response.iter_content.return_value=[buf.getvalue() or b'corrupt']
            try:client.download('https://example.invalid',root/'photo')
            except cli.ScrapeError:assert not valid
            else:assert valid
    app=Bridge.__new__(Bridge)
    for stem,valid in [('site.com@300MIUM-1462',True),('MIUM-1462',True),
                       ('300MIUM-1463',False),('301MIUM-1462',False),
                       ('300MIUM-1462 ABC-123',False),('300MIUM-1462-1-C',False)]:
        video=root/(stem+'.mp4')
        video.write_bytes(b'x')
        try:app.download_inventory(dict(h='a'*40,code='MIUM-1462',src='JavDB'),root,video,[dict(name=video.name,progress=1,size=1)])
        except Stop:assert not valid,stem
        else:assert valid,stem
    print('PASS cover decoding, exact MIUM alias and split safeguards')
