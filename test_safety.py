"""Isolated regression suite with real SQLite and temporary Linux files."""
import os,sys,tempfile,time,json,hashlib
from pathlib import Path
from unittest.mock import Mock,patch
from contextlib import contextmanager

import bridge as mod, panel
from bridge import Bridge, Stop
from types import SimpleNamespace as NS

def response(x):return NS(json=lambda:x)
@contextmanager
def fixture():
 with tempfile.TemporaryDirectory() as tmp:
  root=Path(tmp)
  keys=['STATE','SSD','LIBRARY','SCRATCH','WATCH_DIR','WATCH_NORMAL_DIR']
  for n in keys:(root/n).mkdir()
  settings={n:str(root/n) for n in keys}
  settings.update(EMBY_KEY='fake',EMBY='http://127.0.0.1:1',ALLOW_SHARED_DEVICE='yes',EMBY_LIBRARY=str(root/'LIBRARY'),RESERVE_GIB='0',LTX_REPLACE='yes',WATCH_LTX='yes',WATCH_STABLE='10')
  with patch.dict(os.environ,settings,clear=True),patch('bridge.remote',side_effect=AssertionError('network prohibited')):
   b=Bridge()
   b.next_scan=b.check_after=b.next_prune=b.next_probe=10**12
   b.notify_library=Mock()
   b.scrape=Mock(return_value=root/'STATE')
   for n in mod.ART:(root/'STATE'/n).write_bytes(b'<movie><title>TEST-123</title><id>TEST-123</id></movie>' if n.endswith('.nfo') else b'image')
   try:yield root,b
   finally:b.db.close();b.lock.close()
def scan(b):
 b.scan()
 b.observed={k:v-20 for k,v in b.observed.items()}
 b.scan()
def row(path,id='71'):
 return dict(Id=id,Name='TEST-123',Path=str(path),MediaSources=[dict(Path=str(path),Size=path.stat().st_size)])
def indexed(b,src):
 b.emby=lambda *a,**kw:response({'Items':[row(src,'72')],'TotalRecordCount':1})
def task(b):
 return dict(b.db.execute('select * from tasks order by rowid desc limit 1').fetchone())

# Real move/exchange/verify/retire, fake ffprobe and Emby.
def overwrite(fault):
 with fixture() as (root,b):
  code='TEST-123';dest=b.lib/code;dest.mkdir()
  old=dest/(code+'.mp4');old.write_bytes(b'original')
  incoming=root/'WATCH_DIR'/(code+('-1' if fault=='split' else '')+'.mp4')
  incoming.write_bytes(b'first disc only' if fault=='split' else b'incoming')
  if fault=='split':(incoming.parent/'TEST-123-2.mp4').write_bytes(b'first disc only')
  reads=[]
  def probe(p):
   reads.append(Path(p).read_bytes())
   return (3840,2160) if reads[-1]==b'new-4K' else (1920,1080)
  def emby(path,**kw):
   if path=='Items':return response({'Items':[row(old)],'TotalRecordCount':1})
   if path=='Library/VirtualFolders':return response([dict(Locations=[str(b.lib)])])
   assert path=='SegmentLoop/State/71'
   if fault=='swap':
    other=root/'incoming-4K.mp4';other.write_bytes(b'new-4K');other.replace(old)
   if fault=='404':raise Stop('接口 HTTP 404')
   return response({'Revision':'rev','Segments':[]})
  b.emby=emby

  # Allow async NAS attribute changes before simulating WATCH_STABLE.
  time.sleep(.5)
  scan(b)
  if fault=='split':
   assert not b.db.execute('select * from tasks').fetchall()
   assert old.exists() and incoming.exists()
   print('PASS numeric split blocked');return
  with patch.object(mod,'resolution',side_effect=probe):
   b.cycle();t=task(b)
   if fault in ('swap','404'):
    assert t['error'] and incoming.exists(),t
    assert old.read_bytes()==(b'new-4K' if fault=='swap' else b'original')
    assert not (dest/'TEST-123-LTX.mp4').exists()
    print('PASS retained both sources:',fault);return
   assert t['phase']=='indexing',t
   assert reads.count(b'original')==1
   new=dest/'TEST-123-LTX.mp4'
   backup=root/('.bridge-backup-'+t['h'])
   indexed(b,new)
   if fault=='post':
    (backup/old.name).write_bytes(b'new-4K')
    b.cycle()
    assert task(b)['error'] and (backup/old.name).read_bytes()==b'new-4K'
    print('PASS changed backup blocked');return
   with patch.object(Path,'unlink',side_effect=OSError('interrupted')):
    b.cycle()
   assert task(b)['error'] and list(backup.glob('.retiring-*'))
   b.db.execute("update tasks set error=''")
   b.cycle()
   assert task(b)['phase']=='done' and not backup.exists()
   print('PASS interrupted cleanup resumed, original probed once')
for mode in ('swap','split','404','post','restart'):overwrite(mode)
for suffix in ['-1','-2','.CD.1','-CD_1','-part-2',' disc 01']:
 assert not mod.filename_code('TEST-123'+suffix)
# Completed VM task. Unknown files block cleanup even after indexing.
with fixture() as (root,b),patch.object(mod,'resolution',return_value=(1920,1080)):
 h='a'*40;folder=b.thunder.folder(h);folder.mkdir(parents=True)
 video=folder/'OTHER-987.mp4';video.write_bytes(b'other movie')
 sub=folder/'OTHER-987.srt';sub.write_bytes(b'subtitle')
 b.db.execute("insert into tasks values(?, 'TEST-123','JavDB','new','waiting','')",(h,))
 b.thunder.key='k'*64
 b.thunder.assign(h)
 b.initial_hits=Mock(return_value=[])
 def complete():
  files=[dict(name=f.name,size=f.stat().st_size,progress=1) for f in (video,sub)]
  b.db.execute("update thunder_jobs set tid='1',files=?,ready=1 where h=?",(json.dumps(files),h))
 complete()
 b.cycle()

 assert '番号' in task(b)['error'] and video.exists(),task(b)
 video=video.rename(folder/'TEST-123.mp4')
 sub=sub.rename(folder/'TEST-123.chs.srt')
 complete()
 b.db.execute("update tasks set error=''")
 b.cycle()
 assert not task(b)['error'],task(b)
 more=b.lib/'TEST-123';final=more/'TEST-123.mp4'
 assert final.read_bytes()==video.read_bytes()

 assert (more/'TEST-123.zh-Hans.srt').read_bytes()==sub.read_bytes()
 extra=folder/'unlisted.txt';extra.touch()
 indexed(b,final);b.cycle();b.cycle()
 assert task(b)['error'] and not b.db.execute('select authorized from thunder_source').fetchone()[0]
 extra.unlink();b.db.execute("update tasks set error=''")
 b.cycle()
 assert b.db.execute('select authorized from thunder_source').fetchone()[0]>0,task(b)
 print('PASS wrong VM code blocked; subtitles verified; unknown file blocks cleanup')
with fixture() as (root,b):
 # Temporary outage while an early 4K candidate is indexed; unexpired empty catalog.
 path=root/'WATCH_NORMAL_DIR'/'TEST-123.mp4';path.write_bytes(b'4k')
 loc=b.lib/'TEST-123';loc.mkdir();ltx=loc/'TEST-123-LTX.mp4';ltx.write_bytes(b'ltx')
 scan(b);b.catalog_items=[];b.catalog_until=time.monotonic()+80;indexed(b,ltx)
 with patch.object(mod,'resolution',return_value=(3840,2160)):b.cycle()

 assert task(b)['phase']=='indexing' and ltx.read_bytes()==b'ltx',task(b)
 assert (b.target(task(b))/'TEST-123.mp4').read_bytes()==b'4k'
 print('PASS stale negative cannot skip 4K coexistence')
with fixture() as (root,b):
 # FC2 alias in Emby title; other search terms in /status succeed.
 code='FC2-1234567';h='e'*40;dest=b.lib/code;dest.mkdir()
 f=dest/(code+'.mp4');f.write_bytes(b'video');(dest/'.bridge').write_text(h)
 b.db.execute("insert into tasks values(?,?,'JavDB','inbox','indexing','')",(h,code))
 b.db.execute("insert into inbox_copies values(?,?,?)",(h,f.name,b.identity(f)))
 def alternate(path,params):
  items=[dict(row(f),Name='FC2-PPV-1234567')] if params.get('SearchTerm')=='FC2-PPV-1234567' else []
  return response({'Items':items,'TotalRecordCount':len(items)})
 b.emby=alternate
 assert b.status(code)['count']==1 and b.verify_item(h)['indexed']

 print('PASS FC2 status and verification agree')
with fixture() as (root,b):
 for i in range(21):
  b.db.execute("insert into tasks values(?,?,'LTX','inbox','local','')",(str(i),'TEST-'+str(i)))
 b.step=Mock(return_value='indexing');b.cycle()
 assert b.step.call_args.args[0]['h']=='0'
 assert '0' in [x['h'] for x in panel.live(b,os.environ)['tasks']]

 assert len(panel.live(b,os.environ,page=1)['tasks'])==1
 assert panel.live(b,os.environ,search='TEST-20')['total']==1
 print('PASS first job visible, paging and filter')
with fixture() as (root,b):
 b.emby=lambda name:response([dict(ItemId='1',Name='Test',Locations=[str(b.lib)],LibraryOptions={'EnableChapterImageExtraction':True,'ExtractChapterImagesDuringLibraryScan':True})] if name=='Library/VirtualFolders' else [dict(Key='RefreshChapterImages',Triggers=[],State='Idle')])

 result=b.preview_mode({'revision':b.revision})
 assert result['scan'] and result['warning']
 print('PASS read actual preview state even without daily trigger')
with fixture() as (root,b):
 pages=[]
 def paged(name,params):
  if 'SearchTerm' in params:return response(dict(TotalRecordCount=0,Items=[]))
  pages.append(params['StartIndex'])
  return response(dict(TotalRecordCount=13322,Items=[dict(Id=i,Name='unrelated') for i in range(params['StartIndex'],min(13322,params['StartIndex']+params['Limit']))]))
 b.emby=paged

 assert not b.initial_hits('TEST-123') and not b.initial_hits('TEST-124')
 assert len(pages)==27,len(pages)
 print('PASS 13322 items, two initial checks share 27 full-library pages')
# Misclassified subtitles use another parser than the video.
bad='OTHER_987.srt'
assert mod.filename_code(Path(bad).stem)=='OTHER-987'

try:Bridge.subtitle_map(['TEST-123.mp4',bad],'TEST-123-LTX')
except Stop:pass
else:raise AssertionError()
print('PASS conflicting underscore subtitle blocked')
# fnOS can update ACLs immediately after exclusive creation, before path stat.
with tempfile.TemporaryDirectory() as td:
 p=Path(td)/'.part'
 with p.open('xb') as f:
  before=os.fstat(f.fileno())
  time.sleep(.02)
  p.chmod(0o640)
  assert p.stat().st_ctime_ns!=before.st_ctime_ns
  Bridge.check_open_part(p,before,False)
  def rejected(st,existing=False):
   try:Bridge.check_open_part(p,st,existing)
   except Stop:pass
   else:raise AssertionError('changed partial accepted')
  rejected(before,True)
  q=Path(td)/'other'
  os.link(p,q);rejected(before);q.unlink()
  f.write(b'x');f.flush();rejected(before);rejected(os.fstat(f.fileno()))
  p.rename(q);p.symlink_to(q);rejected(os.fstat(f.fileno()),True)
  p.unlink();p.touch();rejected(before)
 print('PASS only a fresh, empty, unchanged inode tolerates an ACL timestamp update')

# Simulate a crash between creation of .part and persistence of its receipt.
with fixture() as (root,b),patch.object(mod,'resolution',return_value=(1920,1080)):
 f=root/'WATCH_DIR'/'TEST-123.mp4';f.write_bytes(b'data')
 scan(b);t=task(b);b.initial_hits=Mock(return_value=[])
 stage=b.stage_dir(t);stage.mkdir();(stage/'.part').touch()
 b.cycle()
 assert '无归属' in task(b)['error'] and f.exists()

 b.quarantine_part(task(b))
 assert not (stage/'.part').exists() and list(b.lib.glob('.bridge-quarantine-*')) and f.exists()
 print('PASS orphan quarantined without deletion')

# No task can claim a staged movie by name or byte length alone.
for fault in ('same-size','different-size','marker-link','marker-owner','race','changed-source','changed-target'):
 with fixture() as (root,b),patch.object(mod,'resolution',return_value=(1920,1080)):
  video=root/'WATCH_DIR'/'TEST-123.mp4';video.write_bytes(b'video')
  scan(b);t=task(b);b.initial_hits=Mock(return_value=[])
  stage=b.stage_dir(t);stage.mkdir()
  out=stage/'TEST-123-LTX.mp4';marker=stage/'.bridge'
  protected=root/'untouched';protected.write_bytes(b'keep')
  if fault=='same-size':out.write_bytes(b'other')
  if fault=='different-size':out.write_bytes(b'longer')
  if fault=='marker-link':os.link(protected,marker)
  if fault=='marker-owner':marker.write_text('a'*64)
  b.try_move=Mock(return_value=False)
  rename,quality=mod.exchange,mod.mark_quality
  def intercept(src,dst,*opts):
   if fault=='race' and dst==out:out.write_bytes(b'racing file')
   return rename(src,dst,*opts)
  def changed(*args):
   quality(*args)
   if fault=='changed-source':video.write_bytes(b'new source')
   if fault=='changed-target':out.write_bytes(b'other')
  with patch.object(mod,'exchange',side_effect=intercept),patch.object(mod,'mark_quality',side_effect=changed):
   b.cycle()
  assert task(b)['error'] and not b.target(t).exists() and video.exists(),(fault,task(b))
  assert protected.read_bytes()==b'keep'
  if fault=='marker-owner':assert marker.read_text()=='a'*64
  if fault in ('same-size','changed-target'):assert out.read_bytes()==b'other'
  if fault=='different-size':assert out.read_bytes()==b'longer'
  if fault=='race':assert out.read_bytes()==b'racing file'
  if fault=='changed-source':assert out.read_bytes()==b'video' and video.read_bytes()==b'new source'
print('PASS protected stage collisions, marker hardlink, receipt and source changes')

for folder,suffix in [('WATCH_DIR','-LTX'),('WATCH_NORMAL_DIR','')]:
 with fixture() as (root,b),patch.object(mod,'resolution',return_value=(1920,1080)):
  movie=root/folder/'TEST-123.mp4';movie.write_bytes(b'video')
  sibling=root/'retained-copy';os.link(movie,sibling)
  sub=movie.with_suffix('.chs.srt');sub.write_bytes(b'caption')
  other=movie.with_name('TEST-1234.srt');other.write_bytes(b'other')
  scan(b);b.initial_hits=Mock(return_value=[]);b.cycle()
  t=task(b);assert t['phase']=='indexing',t
  dest=b.target(t);main=dest/('TEST-123'+suffix+'.mp4')
  assert not movie.exists() and main.samefile(sibling)
  assert (main.with_suffix('.zh-Hans.srt')).read_bytes()==sub.read_bytes()
  assert len(list(dest.glob('*.srt')))==1 and other.exists()
  indexed(b,main);b.cycle()
  assert task(b)['phase']=='done' and sub.read_bytes()==b'caption' and sibling.read_bytes()==b'video'
print('PASS both inboxes import matching subtitles only; hardlinked videos retain their inode')
for fault in ('symlink','conflict','changed'):
 with fixture() as (root,b),patch.object(mod,'resolution',return_value=(1920,1080)):
  movie=root/'WATCH_DIR'/'TEST-123.mp4';movie.write_bytes(b'video')
  sub=movie.with_suffix('.chs.srt')
  if fault=='symlink':sub.symlink_to(movie)
  else:sub.write_bytes(b'caption')
  if fault=='conflict':movie.with_suffix('.zh-Hans.srt').write_bytes(b'other')
  scan(b);b.initial_hits=Mock(return_value=[])
  quality=mod.mark_quality
  def change_sub(*args):
   quality(*args)
   if fault=='changed':sub.write_bytes(b'changed')
  with patch.object(mod,'mark_quality',side_effect=change_sub):b.cycle()
  assert task(b)['error'] and sub.exists() and movie.read_bytes()==b'video' and not b.target(task(b)).exists()
print('PASS inbox subtitle symlink, conflict and mid-copy change stop publishing and restore the video')

for route in ('online','offline','disabled','ed2k'):
 with fixture() as (root,b):
  os.environ.update(LTX_REPLACE='no',THUNDER_FIRST='no' if route=='disabled' else 'yes')
  b.candidates=Mock(return_value={})
  b.matches=Mock(return_value=[dict(id='71',ltx=False)])
  b.indexed_uhd=Mock(return_value=False)
  b.thunder.key='local-test';b.thunder.online=Mock(return_value=route in ('online','disabled'))
  source={'ed2k':'ed2k://|file|TEST-123.mp4|456|'+'a'*32+'|/'} if route=='ed2k' else {'magnet':'magnet:?xt=urn:btih:'+'a'*40}
  result=b.enqueue(dict(code='TEST-123',src='LTX',sizeBytes=123,**source))
  h=result['h'];assert result['phase']=='skipped'
  assert not b.thunder.dispatch(dict(op='poll'),b'')
  os.environ['LTX_REPLACE']='yes'
  assert b.recheck()==1 and task(b)['phase']=='queued'
  assert b.thunder.row(h)
  assert b.db.execute('SELECT estimate FROM thunder_space WHERE h=?',(h,)).fetchone()[0]==(456 if route=='ed2k' else 123)
print('PASS deferred LTX policy recheck keeps the downloader and estimate without assigning a skipped job')
with fixture() as (root,b):
 b.candidates=Mock(return_value={})
 b.matches=Mock(return_value=[])
 b.thunder.key='test'
 b.thunder.online=Mock(return_value=True)
 p=dict(code='TEST-123',src='JavDB',magnet='magnet:?xt=urn:btih:'+'a'*40)
 h=b.enqueue(p)['h']
 b.db.execute("UPDATE tasks SET phase='cancelled', error='old error' WHERE h=?",(h,))
 b.db.execute("UPDATE thunder_jobs SET tid='777',detail='错误：上一次回传' WHERE h=?",(h,))
 old=b.thunder.row(h)
 b.candidates=Mock(return_value={})
 b.matches=Mock(return_value=[dict(id='21',ltx=False)])
 assert b.enqueue(p)['conflict'] and task(b)['phase']=='cancelled'
 try:b.enqueue(dict(p,src='LTX'))
 except Stop:pass
 else:raise AssertionError('relabelled a cancelled download')
 b.candidates=Mock(return_value={})
 b.matches=Mock(return_value=[])
 assert b.enqueue(p)['phase']=='queued'
 claim=b.thunder.row(h)
 assert not task(b)['error'] and not claim['detail']
 assert claim['nonce']==old['nonce'] and claim['tid']=='777'
 print('PASS cancelled requeue keeps the original claim and survives a conflict without duplicating downloads')
# No real network request: mocked process returns the actual normalized scraper ID.
import scrape_cli
with fixture() as (root,b):
 code=mod.code_of('FC2-PPV-1234567')
 normalized=scrape_cli.normalized_code(code)
 def cli(argv,**kw):
  for name in mod.ART:
   (kw['cwd']/name).write_text('<movie><id>'+normalized+'</id></movie>' if name.endswith('.nfo') else 'img')
  return NS(returncode=0)
 with patch.object(mod.subprocess,'run',side_effect=cli):

  assert Bridge.scrape(b,dict(code=code,src='JavDB',h='f'*40))
  assert code==normalized=='FC2-1234567'
 print('PASS FC2 scraper normalized')
with fixture() as (root,b):
 b.db.execute("insert into tasks values('d','DEMO-100','LTX','inbox','deferred','')")
 b.db.execute("insert into deferred values('d',1,0,'retry')")
 b.step=Mock(return_value='done')
 for i in range(5):
  b.db.execute("insert into tasks values(?,?,'LTX','inbox','local','')",(str(i),'TEST-'+str(i+100)))
  b.cycle()

 assert any(call.args[0]['h']=='d' for call in b.step.call_args_list[:2])
 print('PASS deferred job served in two cycles')

# Atomic installer swap on Linux with mocked systemctl, including failed health rollback.
import fnos_boot as boot
with tempfile.TemporaryDirectory() as tmp:
 root=Path(tmp);app=root/'app';live=app/'web-v04';stage=app/('release-'+'b'*16)
 live.mkdir(parents=True);stage.mkdir()
 (app/'scrape_cli.py').touch()
 (live/'scrape_cli.py').symlink_to('../scrape_cli.py')
 unit=root/'nasbridge.service';unit.write_text('ExecStart=/usr/bin/python3 -B '+str(live/'bridge.py')+'\n')
 for n in boot.RELEASE:
  (live/n).write_bytes(b'# old')
  (stage/n).write_bytes(b'# new')
 prior=boot.release_hash(live)
 want=boot.prepare_stage(stage)
 with patch.object(boot,'unit',unit),patch.object(boot,'base',root),patch.object(boot,'require_idle',return_value='mock'),patch.object(boot.subprocess,'run') as ctl,patch.object(boot,'ready',side_effect=[RuntimeError('bad build'),None]):
  try:boot.upgrade(stage.name,want,prior)
  except RuntimeError as e:assert str(e)=='bad build'
  else:raise AssertionError('no rollback')
  assert boot.release_hash(live)==prior
  assert all((live/n).read_bytes()==b'# old' for n in boot.RELEASE)
  print('PASS atomic swap and failed health check rollback',prior)

with fixture() as (root,b):
 for name in ('TEST-500-A.mp4','TEST-500-B.mp4'):
  (root/'WATCH_DIR'/name).write_bytes(b'part')
 scan(b)
 assert not b.db.execute('select h from tasks').fetchall()
 print('PASS grouped split release not imported')

# Real, bounded, loopback-only HTTP. A blocked Emby query cannot stall /live.
import threading,requests
with fixture() as (root,b),patch.dict(os.environ,TOKEN='local-test-token',PANEL_KEY='panel-test-key'):
 entered,release=threading.Event(),threading.Event()
 def slow(*args,**kw):
  entered.set()
  assert release.wait(5)
  return {'count':0,'versions':[],'ltx':False}
 with mod.PanelServer(('127.0.0.1',0),mod.API) as server,patch.object(Bridge,'status',slow):
  server.app=b
  url='http://127.0.0.1:'+str(server.server_port)
  def post(route,key,body=None):
   return requests.post(url+route,json=body if body is not None else dict(code='TEST-123'),headers=dict(Authorization='Bearer '+key),timeout=6)
  serve=threading.Thread(target=server.serve_forever,daemon=True)
  serve.start()
  replies=[]
  worker=threading.Thread(target=lambda:replies.append(post('/status',os.environ['TOKEN'])))
  try:
   worker.start()
   assert entered.wait(2)
   with b.apply_lock:
    assert post('/settings/live',os.environ['PANEL_KEY']).ok and not replies
   key=os.environ['TOKEN']
   h='a'*40
   b.db.execute("insert into tasks values(?,'FC2-123456','LTX','new','waiting','')",(h,))
   b.db.execute("insert into thunder_jobs(h,detail,pct) values(?,'迅雷下载中',31)",(h,))
   for i in range(105):
    b.db.execute("insert into tasks values(?,'FC2-123456','JavDB','new',?,'')",(str(i),('done','cancelled','skipped')[i%3]))
   def find():return post('/tasks',key,dict(code='FC2-PPV-123456')).json()
   assert len(find())==1 and find()[0]['h']==h and find()[0]['pct']==31 and find()[0]['src']=='LTX'
   assert post('/tasks',key).json()==[] and post('/tasks',key,dict(code='')).status_code==400
   assert post('/tasks',key,dict(h=h)).json()[0]['code']=='FC2-123456'
   b.db.execute("update tasks set error='test' where h=?",(h,))
   assert find()[0]['error']=='test'
   b.db.execute("update tasks set phase='cancelled' where h=?",(h,))
   assert find()==[]
   print('PASS exact active task by code beyond 100 rows during a blocked Emby request')
  finally:
   release.set()
   worker.join()
   server.shutdown();serve.join()
  assert replies[0].ok
  print('PASS blocked status and writer do not block live reads')

# Assert a busy server is not stopped even during an upgrade.
with tempfile.TemporaryDirectory() as tmp:
 root=Path(tmp);(root/'state').mkdir()
 import sqlite3
 con=sqlite3.connect(root/'state/tasks.db')
 con.execute('create table tasks(phase text)')
 con.execute("insert into tasks values ('indexing')")
 con.commit();con.close()
 with patch.object(boot,'base',root):
  try:boot.require_idle()
  except RuntimeError as exc:assert 'Pending' in str(exc)
  else:raise AssertionError('busy guard failed')
 print('PASS installer rejects pending task before swap')
with fixture() as (root,b):
 b.thunder.key='k'*64
 b.candidates=Mock(return_value={})
 b.matches=lambda code,**kw:[]
 uri='ed2k://|file|FC2-PPV-1234567.mp4|50|'+'e'*32+'|/'
 for name in ['FC2-PPV-12345678.mp4','.FC2-PPV-1234567.mp4']:
  try:b.enqueue(dict(code='FC2-1234567',src='LTX',ed2k=uri.replace('FC2-PPV-1234567.mp4',name)))
  except Stop:pass
  else:raise AssertionError('unsafe FC2 name')
 assert b.enqueue(dict(code='FC2-1234567',src='LTX',ed2k=uri))['phase']=='queued'
 mag='magnet:?xt=urn:btih:'+'c'*40
 assert mod.infohash(mag+'&xt=urn:btmh:1220'+'a'*64)=='c'*40
 for duplicate in ('bad','a'*40):
  try:mod.infohash(mag+'&xt=urn:btih:'+duplicate)
  except Stop:pass
  else:raise AssertionError('ambiguous BTIH')
 print('PASS FC2 aliases, mismatched ED2K digits, hidden files and ambiguous magnets')
with fixture() as (root,b):
 b.thunder.key='k'*64
 b.candidates=Mock(return_value={})
 b.matches=lambda code,**kw:[]
 os.environ['SSD_RESERVE_GIB']='0'
 uri='ed2k://|file|TEST-103-LTX.mp4|9|'+'a'*32+'|/'
 try:b.enqueue(dict(code='OTHER-101',src='LTX',ed2k=uri))
 except Stop:pass
 else:raise AssertionError('mismatched ED2K accepted')
 os.environ['LTX_REPLACE']='no'
 b.candidates=Mock(return_value={})
 b.matches=lambda code,**kw:[{'ltx':False}]
 b.indexed_uhd=lambda hits:False
 skip=b.enqueue(dict(code='TEST-104',src='LTX',ed2k=uri.replace('103','104').replace('a'*32,'b'*32)))
 assert skip['phase']=='skipped' and b.thunder.row(skip['h'])
 b.candidates=Mock(return_value={})
 b.matches=lambda code,**kw:[]
 h=b.enqueue(dict(code='TEST-103',src='LTX',ed2k=uri))['h']
 assert b.enqueue(dict(code='TEST-103',src='LTX',ed2k=uri))['h']==h
 b.db.execute("update tasks set phase='waiting' where h=?",(h,))
 x=b.thunder
 p=x.dispatch(dict(op='poll'),None)
 assert p['ed2k']==uri
 waiting=dict(h=h,src='LTX',code='TEST-103',mode='new',phase='waiting')
 with patch.object(b,'target',side_effect=AssertionError('progress touched library disk')):
  assert b.step(waiting)=='waiting'
  b.db.execute("UPDATE thunder_jobs SET detail='错误：测试' WHERE h=?",(h,))
  try:b.step(waiting)
  except Stop as exc:assert '测试' in str(exc)
  else:raise AssertionError('waiting fast path swallowed an error')
  b.db.execute("UPDATE thunder_jobs SET detail='' WHERE h=?",(h,))
 p.update(tid='777')
 x.dispatch(dict(p,op='progress',pct=100),None)
 files=[dict(name='TEST-103-LTX.mp4',original='index.html',size=9)]
 x.dispatch(dict(p,op='plan',files=files),None)
 data=b'testvideo'
 x.dispatch(dict(p,op='chunk',index=0,offset=0,digest=hashlib.sha256(data).hexdigest()),data)
 with patch.object(x,'transfer_active',return_value=True),patch.object(b,'download',side_effect=AssertionError('re-probed media during transfer')):
  assert b.step(waiting)=='waiting'
 print('PASS waiting tasks avoid media disk probes and still report downloader errors')
 t=dict(h=h,src='LTX',code='TEST-103',mode='new',phase='cleanup')
 dest=b.target(t)
 dest.mkdir()
 src=b.download(t)
 dst=dest/src.name
 dst.write_bytes(data)
 (dest/'.bridge').write_text(h)
 b.check_download(t,dest)
 b.db.execute("insert into qb_copies values(?,?,?,?)",(h,dst.name,b.identity(dst),b.identity(src)))
 b.db.execute("update tasks set phase='cleanup' where h=?",(h,))
 b.search_items=lambda *args:[]
 assert b.step(t)=='cleanup' and not x.dispatch(dict(op='poll'),None)
 b.search_items=lambda *args:[dict(Id='test',MediaSources=[dict(Path=str(dst),Size=9)])]
 assert b.step(t)=='cleanup' and src.exists()
 assert x.dispatch(dict(op='poll'),None)['action']=='cleanup'
 x.dispatch(dict(p,op='cleaned',deleted=True),None)
 assert b.step(t)=='done' and not src.exists() and dst.read_bytes()==data
 print('PASS ED2K offline route, index guard, explicit acknowledgement and safe cleanup')

# Run with TMPDIR on a reflink capable volume to test the actual kernel clone.
with fixture() as (root,b):
 b.thunder.key='k'*64
 b.initial_hits=lambda code:[]
 b.candidates=Mock(return_value={})
 b.matches=lambda code,**kw:[]
 b.dimensions=lambda path:(3840,2160)
 h=b.enqueue(dict(code='TEST-123',src='LTX',ed2k='ed2k://|file|TEST-123-LTX.mp4|65536|'+'c'*32+'|/'))['h']
 t=task(b)
 x=b.thunder
 assert b.step(t)=='waiting' and not b.scrape.called
 assert x.folder(h).parent==b.lib and not (b.ssd/'thunder'/h).exists()
 def phase(name):
  b.db.execute('update tasks set phase=? where h=?',(name,h))
  return task(b)
 t=phase('waiting')
 p=x.dispatch(dict(op='poll'),None)
 p.update(tid='789')
 x.dispatch(dict(p,op='progress',pct=100),None)
 x.dispatch(dict(p,op='plan',files=[dict(name='TEST-123-LTX.mp4',size=65536)]),None)
 data=b'Z'*65536
 x.dispatch(dict(p,op='chunk',index=0,offset=0,digest=hashlib.sha256(data).hexdigest()),data)
 dst=b.target(t)/'TEST-123-LTX.mp4'
 try:result=b.step(t)
 except Stop as exc:
  assert '不支持文件克隆' in str(exc) and not dst.exists() and x.folder(h).exists(),str(exc)
  print('PASS non-reflink volume refused extra copy')
 else:
  assert result=='indexing' and dst.read_bytes()==data
  indexed(b,dst)
  b.search_items=lambda *a:[row(dst)]
  assert b.step(phase('indexing'))=='cleanup'
  assert b.step(phase('cleanup'))=='cleanup'
  assert x.dispatch(dict(op='poll'),None)['action']=='cleanup'
  x.dispatch(dict(p,op='cleaned',deleted=True),None)
  assert b.step(task(b))=='done' and not x.folder(h).exists() and dst.read_bytes()==data
  print('PASS direct write, real FICLONE, indexed receipt and cleanup')

with fixture() as (root,b):
 os.environ['MAX_DOWNLOADS']='3'
 b.thunder.key='k'*64
 x=b.thunder
 x.dispatch(dict(op='poll',many=True),None)
 b.candidates=Mock(return_value={})
 b.matches=lambda code,**kw:[]
 b.initial_hits=lambda code:[]
 items=[]
 for i in range(1,5):
  items.append(b.enqueue(dict(code=f'SCHED-10{i}',src='JavDB',
     magnet='magnet:?xt=urn:btih:'+str(i)*40,sizeBytes=10))['h'])
 def waiting():
  return [r[0] for r in b.db.execute("select h from tasks where phase='waiting' and error='' order by rowid")]
 b.cycle()
 assert waiting()==items[:3] and not b.scrape.called, list(b.db.execute('select * from tasks'))
 want=x.dispatch(dict(op='reserve',free=50*2**30),None)['wanted']
 assert set(want)==set(items[:3])
 x.dispatch(dict(op='reserve',free=49*2**30,held=want),None)
 jobs=x.dispatch(dict(op='poll',many=True),None)['jobs']
 assert len(jobs)==3
 for i,j in enumerate(jobs):
  j.update(tid=str(i+100))
  x.dispatch(dict(j,op='progress',pct=5),None)
 j=jobs[-1]
 assert x.dispatch(dict(j,op='finish'),None)['turn']
 x.dispatch(dict(j,op='plan',files=[dict(name='SCHED-103.mp4',size=10)]),None)
 b.cycle()
 assert waiting()==items and not b.scrape.called
 assert items[3] in x.dispatch(dict(op='reserve',free=49*2**30),None)['wanted']
 print('PASS configured concurrency, fourth admitted while third writes, no premature scraping')
