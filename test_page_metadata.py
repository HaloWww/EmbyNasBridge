"""Isolated page-to-NFO regression tests. Only generated images and local files."""
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

from PIL import Image
import bridge

CODE='TEST-123'
LTX='https://ltxlib.dpdns.org/img/poster.jpg'
JDB='https://c0.jdbstatic.com/covers/a/poster.jpg'
PAGE=dict(ltx=dict(code=CODE,title='Title A',actors=['Actor A'],cover=LTX,genres=['A','4K','LTX破解']),
          javdb=dict(code=CODE,title='Title B',actors=['Actor B'],date='2024-02-29',runtime=96,cover=JDB))


class Response:
    def __init__(self,status=200,content=None):
        self.status_code=status
        self.headers={}
        self.data=io.BytesIO()
        if content is None:Image.new('RGB',(640,320),'white').save(self.data,'JPEG')
        else:self.data.write(content)
    def __enter__(self):return self
    def __exit__(self,*args):self.data.close()
    def iter_content(self,n):yield self.data.getvalue()


class PageTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        config=dict(EMBY='http://127.0.0.1',EMBY_KEY='fake',EMBY_LIBRARY='/movies',EMBY_FOLDER_ID='1234',
                    ALLOW_SHARED_DEVICE='yes',TOKEN='x'*32,RESERVE_GIB='0',SSD_RESERVE_GIB='0',
                    JAVDB_COOKIE='session=private',CACHE_DAYS='30')
        for key in ('STATE','SSD','STAGE','LIBRARY','SCRATCH'):
            path=self.root/key
            path.mkdir()
            config[key]=str(path)
        env=patch.dict(os.environ,config)
        env.start()
        self.addCleanup(env.stop)
        deny=patch('requests.sessions.Session.request',side_effect=AssertionError('external request'))
        deny.start()
        self.addCleanup(deny.stop)
        self.b=self.connect()
        self.payload=dict(code=CODE,magnet='magnet:?xt=urn:btih:'+'1'*40,src='LTX',page=PAGE)

    def connect(self):
        b=bridge.Bridge()
        b.thunder.key='k'*64
        b.candidates=lambda c:{}
        self.addCleanup(b.lock.close)
        self.addCleanup(b.db.close)
        self.addCleanup(b.e.close)
        return b

    def submit(self):
        h=self.b.enqueue(self.payload)['h']
        return dict(self.b.db.execute('SELECT * FROM tasks WHERE h=?',(h,)).fetchone())

    def delete_request(self,h):
        row=self.b.db.execute("""SELECT t.h,t.code,t.src,t.phase,i.ticket,coalesce(j.tid,'') AS tid
            FROM tasks t JOIN task_identity i USING(h) LEFT JOIN thunder_jobs j USING(h) WHERE t.h=?""",(h,)).fetchone()
        return dict(row,confirm=True)

    def test_remove_download_confirm_then_receipt(self):
        b=self.b
        h=self.submit()['h']
        other='2'*40
        b.db.execute("UPDATE tasks SET phase='waiting'")
        b.db.execute("UPDATE thunder_jobs SET tid='42',pct=99")
        b.db.execute("UPDATE thunder_space SET received=12345")
        b.db.execute("INSERT INTO tasks VALUES(?,'TEST-222','LTX','new','waiting','')",(other,))
        b.thunder.assign(other)
        b.db.execute("UPDATE thunder_jobs SET tid='73' WHERE h=?",(other,))
        b.db.execute("UPDATE thunder_space SET received=88 WHERE h=?",(other,))
        cache=b.state/h
        cache.mkdir(exist_ok=True)
        (cache/'movie.nfo').write_bytes(b'test')
        request=self.delete_request(h)
        for changes in (dict(tid='73'),dict(phase='queued'),dict(ticket='old'),dict(code='TEST-222'),dict(confirm=False)):
            with self.assertRaises(bridge.Stop):b.remove_task(dict(request,**changes))
        self.assertFalse(b.db.execute('select 1 from thunder_deletions').fetchone())
        self.assertTrue(b.remove_task(request)['pending'])
        live=bridge.panel.live(b,bridge.env,status='active')
        self.assertEqual(live['tasks'][0]['stageLabel'],'删除中')
        self.assertTrue(cache.exists())
        self.assertEqual(b.thunder.row(h)['tid'],'42')
        self.assertTrue(b.remove_task(self.delete_request(h))['pending'])
        self.assertEqual(b.db.execute('SELECT count(*) FROM thunder_deletions').fetchone()[0],1)
        def poll():
            jobs=b.thunder.dispatch(dict(op='poll',many=True,deleteV1=True,switchDelete=True),None)['jobs']
            return next(j for j in jobs if j.get('action')=='deleteV1')
        claim=poll()
        self.assertTrue(claim['wholeTask'])
        self.assertEqual((claim['tid'],claim['h']),('42',h))
        self.assertFalse(b.thunder.dispatch(dict(claim,op='deleteCheck'),None))
        self.assertTrue(b.thunder.dispatch(dict(claim,op='deleteCheck',switchDelete=True),None)['wholeTask'])
        b.thunder.dispatch(dict(claim,op='deleteReceipt',result='refused'),None)
        self.assertEqual(bridge.panel.live(b,bridge.env,status='failed')['tasks'][0]['stageLabel'],'删除未完成')
        b.finish_removals()
        self.assertTrue(cache.exists())
        self.assertTrue(b.remove_task(self.delete_request(h))['pending'])
        retry=poll()
        self.assertNotEqual(claim['token'],retry['token'])
        with self.assertRaises(ValueError):b.thunder.dispatch(dict(claim,op='deleteReceipt',result='deleted'),None)
        for _ in range(2):b.thunder.dispatch(dict(retry,op='deleteReceipt',result='deleted'),None)
        b.finish_removals()
        b.finish_removals()
        self.assertFalse(cache.exists())
        self.assertEqual(b.thunder.row(other)['tid'],'73')
        self.assertEqual(b.db.execute("SELECT received FROM thunder_space WHERE h=?",(other,)).fetchone()[0],88)
        for name in ('tasks','task_identity','events','page_metadata','ltx_subtitles','thunder_jobs','thunder_space'):
            self.assertFalse(b.db.execute('SELECT 1 FROM '+name+' WHERE h=?',(h,)).fetchone(),name)

    def test_remove_unstarted_and_stale_resubmission(self):
        b=self.b
        h=self.submit()['h']
        request=self.delete_request(h)
        b.db.execute('INSERT INTO thunder_offers SELECT h,nonce FROM thunder_jobs')
        with self.assertRaises(bridge.Stop):b.remove_task(request)
        b.db.execute('DELETE FROM thunder_offers')
        self.assertTrue(b.remove_task(request)['deleted'])
        self.assertEqual(h,self.submit()['h'])
        with self.assertRaises(bridge.Stop):b.remove_task(request)
        self.assertTrue(b.thunder.row(h))

    def test_signed_receiving_files_and_staging_guards(self):
        b=self.b
        t=self.submit()
        h=t['h']
        request=self.delete_request(h)
        folder=b.thunder.folder(h)
        folder.mkdir(parents=True)
        part=folder/'.part-0'
        part.write_bytes(b'partial')
        b.db.execute("UPDATE thunder_jobs SET files=?",('[{"name":"test.mp4"}]',))
        with self.assertRaises(bridge.Stop):b.remove_task(request)
        b.db.execute("INSERT INTO thunder_parts VALUES(?,?,?)",(h,0,b.thunder.signature(part)))
        stage=b.stage_dir(t)
        stage.mkdir()
        original=stage/'unknown.mp4'
        original.write_bytes(b'test')
        with self.assertRaises(bridge.Stop):b.remove_task(request)
        self.assertTrue(part.exists() and original.exists())
        original.unlink()
        self.assertTrue(b.remove_task(request)['deleted'])
        self.assertFalse(folder.exists() or stage.exists())

    def test_remove_inbox_keeps_original_and_library(self):
        b=self.b
        h='4'*64
        b.db.execute("INSERT INTO tasks VALUES(?,'TEST-222','JavDB','inbox','done','')",(h,))
        source=self.root/'original.mp4'
        source.write_bytes(b'original')
        b.db.execute('INSERT INTO imports VALUES(?,?,?)',(h,str(source),b.identity(source)))
        movie=b.lib/'published.mp4'
        movie.write_bytes(b'published')
        folder=b.state/h
        folder.mkdir()
        (folder/'poster.jpg').symlink_to(movie)
        request=self.delete_request(h)
        with self.assertRaises(bridge.Stop):b.remove_task(request)
        self.assertTrue((folder/'poster.jpg').is_symlink())
        (folder/'poster.jpg').unlink()
        shared=self.root/'other.srt'
        shared.write_bytes(b'shared')
        (folder/('subtitle-'+'a'*64+'.srt')).hardlink_to(shared)
        self.assertTrue(b.remove_task(request)['deleted'])
        self.assertEqual(shared.read_bytes(),b'shared')
        self.assertTrue(b.db.execute('SELECT 1 FROM ignored_imports WHERE h=?',(h,)).fetchone())
        self.assertEqual(source.read_bytes(),b'original')
        self.assertEqual(movie.read_bytes(),b'published')

    def test_purge_shared_residue_never_reports_success(self):
        b=self.b
        h=self.submit()['h']
        b.thunder.share=str(self.root/'downloads')
        folder=Path(b.thunder.share)/h
        folder.mkdir(parents=True)
        ad=folder/'unverified.txt'
        ad.write_bytes(b'ad')
        b.db.execute("UPDATE tasks SET phase='waiting'")
        b.db.execute("UPDATE thunder_jobs SET tid='452'")
        self.assertTrue(b.remove_task(self.delete_request(h))['pending'])
        claim=dict(b.db.execute('SELECT * FROM thunder_deletions').fetchone())
        b.thunder.dispatch(dict(claim,op='deleteReceipt',result='deleted'),None)
        b.finish_removals()
        self.assertTrue(ad.exists())
        self.assertEqual(b.db.execute('SELECT state FROM thunder_deletions').fetchone()[0],'residue')
        with self.assertRaises(bridge.Stop):b.remove_task(self.delete_request(h))
        ad.unlink()
        self.assertTrue(b.remove_task(self.delete_request(h))['deleted'])

    def test_purge_delayed_unlink(self):
        b=self.b
        h=self.submit()['h']
        b.thunder.share=str(self.root/'downloads')
        folder=Path(b.thunder.share)/h
        (folder/'nested').mkdir(parents=True)
        pending=folder/'nested'/'old.txt'
        pending.touch()
        b.db.execute("UPDATE tasks SET phase='waiting'")
        b.db.execute("UPDATE thunder_jobs SET tid='452'")
        self.assertTrue(b.remove_task(self.delete_request(h))['pending'])
        claim=dict(b.db.execute('SELECT * FROM thunder_deletions').fetchone())
        b.thunder.dispatch(dict(claim,op='deleteReceipt',result='deleted'),None)
        b.finish_removals()
        self.assertTrue(pending.exists())
        pending.unlink()
        b.finish_removals()
        self.assertFalse(folder.exists())
        self.assertFalse(b.db.execute('SELECT 1 FROM tasks WHERE h=?',(h,)).fetchone())

    def test_origin_and_verified_switch(self):
        import time
        b=self.b
        url='https://javdb.com/v/Ab_123'
        self.payload.update(origin=url+'?private=1#fragment')
        old=self.submit()['h']
        self.assertEqual(b.db.execute('select url from task_origins').fetchone()[0],url)
        self.assertFalse(bridge.panel.origin('https://javdb.com.attacker.invalid/v/ABC'))
        self.assertFalse(bridge.panel.origin('javascript:alert(1)'))
        self.assertTrue(bridge.panel.origin('https://ltxlib.dpdns.org/movie/AB-123'))
        b.db.execute("UPDATE tasks SET phase='waiting'")
        b.db.execute("UPDATE thunder_jobs SET tid='42'")
        b.db.execute("UPDATE thunder_space SET received=12345")
        now=time.monotonic()
        t=b.thunder
        t.last=t.control_seen=now
        request=dict(self.payload,replace=old,replaceTid='42',magnet='magnet:?xt=urn:btih:'+'2'*40,page=None)
        for patch in (dict(src='JavDB'),dict(replaceTid='41'),dict(magnet=self.payload['magnet'])):
            with self.assertRaises(bridge.Stop):b.enqueue(dict(request,**patch))
        with self.assertRaises(bridge.Stop):b.enqueue(request)
        t.switch_agent=now
        with self.assertRaises(bridge.Stop):b.enqueue(request)
        request.update(discardOld=True)
        with b.apply_lock:
            new=b.enqueue(request)['h']
        self.assertEqual(t.slot_count(),1)
        self.assertFalse(b.db.execute('SELECT 1 FROM thunder_pauses').fetchone())
        self.assertEqual(t.row(new)['tid'],'')
        self.assertFalse(any(j.get('action')=='deleteV1' for j in t.dispatch(dict(op='poll',many=True,deleteV1=True),None)['jobs']))
        jobs=t.dispatch(dict(op='poll',many=True,deleteV1=True,switchDelete=True),None)['jobs']
        claim=next(j for j in jobs if j.get('action')=='deleteV1')
        self.assertEqual((claim['historical'],claim['tid'],claim['h']),(2,'42',old))
        self.assertFalse(t.dispatch(dict(claim,op='deleteCheck'),None))
        self.assertTrue(t.dispatch(dict(claim,op='deleteCheck',switchDelete=True),None)['allowed'])
        b.db.execute("UPDATE thunder_jobs SET ready=1 WHERE h=?",(old,))
        self.assertFalse(t.dispatch(dict(claim,op='deleteCheck',switchDelete=True),None))
        self.assertEqual(b.db.execute("SELECT received FROM thunder_space WHERE h=?",(old,)).fetchone()[0],12345)
        self.assertEqual(b.db.execute("SELECT phase FROM tasks WHERE h=?",(old,)).fetchone()[0],'cancelled')
        self.assertEqual(b.load_page(old,CODE),b.load_page(new,CODE))
        self.assertEqual(b.db.execute("SELECT url FROM task_origins WHERE h=?",(new,)).fetchone()[0],url)
        with self.assertRaises(bridge.Stop):b.enqueue(request)
        with self.assertRaisesRegex(bridge.Stop,'之前已经换掉'):
            bridge.Bridge.check_previous(b.db,CODE,old)

    def test_page_scoped_alias(self):
        b=self.b
        item=dict(self.payload,origin='https://javdb.com/v/abc',catalogCode='789TEST-123')
        for bad in ('789TEST-124','789JAC-123','0TEST-123'):
            with self.assertRaises(bridge.Stop):b.enqueue(dict(item,catalogCode=bad))
        h=b.enqueue(item)['h']
        alias=b.db.execute('SELECT alias FROM task_aliases WHERE h=?',(h,)).fetchone()[0]
        video=bridge.Path('789TEST-123.mp4')
        b.check_title(item,video,alias)
        with self.assertRaises(bridge.Stop):b.check_title(item,video)
        with self.assertRaises(bridge.Stop):b.check_title(item,bridge.Path('789TEST-124.mp4'),alias)

    def test_compact_restored_edition(self):
        name='avfan09.com@snos00213hhb_60fps_restored-LTX.mp4'
        item=dict(code='SNOS-213',src='LTX',ed2k='ed2k://|file|'+name+'|7227714459|'+'b'*32+'|/')
        self.assertEqual(bridge.Bridge.download_link(item)[0],'SNOS-213')
        self.b.check_title(item,bridge.Path(name))
        for other in ('00214hhb','002130hhb','00213hhb2','00213other'):
            with self.assertRaises(bridge.Stop):
                bridge.Bridge.download_link(dict(item,ed2k=item['ed2k'].replace('00213hhb',other)))
        with self.assertRaises(bridge.Stop):
            self.b.check_title(item,bridge.Path(name.replace('00213','00214')))

    def test_jac_alias_scope(self):
        for serial in ('150','033'):
            code='JAC-'+serial
            for prefix in ('390','','391'):
                name=prefix+code+'.ltx.mp4'
                item=dict(code=code,src='LTX',ed2k='ed2k://|file|'+name+'|12345|'+'b'*32+'|/')
                if prefix=='391':
                    with self.assertRaises(bridge.Stop):bridge.Bridge.download_link(item)
                    with self.assertRaises(bridge.Stop):self.b.check_title(item,bridge.Path(name))
                else:
                    self.assertEqual(bridge.Bridge.download_link(item)[0],code)
                    self.b.check_title(item,bridge.Path(name))

    def test_ene_alias_scope(self):
        for code in ['ENE-015','ENE-022']:
            name='550'+code+'-LTX.mp4'
            item=dict(code=code,src='LTX',ed2k='ed2k://|file|'+name+'|12345|'+'b'*32+'|/')
            self.assertEqual(bridge.Bridge.download_link(item)[0],code)
            canonical=bridge.Bridge.download_link(item)
            for suffix in ['h='+'A2'*16,'H='+'z7'*16]:
                extended=dict(item,ed2k=item['ed2k'].replace('|/','|'+suffix+'|/'))
                self.assertEqual(bridge.Bridge.download_link(extended),canonical)
            for suffix in ['h='+'A'*31,'h='+'0'*32,'h='+'B'*32+'|s=example.com']:
                with self.assertRaises(bridge.Stop):
                    bridge.Bridge.download_link(dict(item,ed2k=item['ed2k'].replace('|/','|'+suffix+'|/')))
            self.b.check_title(item,bridge.Path(name))
            self.assertTrue(bridge.ltx_subtitle('https://subtitlecat.com/subs/123/550'+code+'-zh-CN.srt',code))
            for wrong in ['551'+code+'.mp4','550ENE-019.mp4','550'+code+'0.mp4']:
                with self.assertRaises(bridge.Stop):bridge.Bridge.download_link(dict(item,ed2k=item['ed2k'].replace(name,wrong)))
                with self.assertRaises(bridge.Stop):self.b.check_title(item,bridge.Path(wrong))

    def test_manual_version_change_without_origin(self):
        b=self.b
        old=b.enqueue(dict(self.payload,src='JavDB'))['h']
        db=b.db
        db.execute("DELETE FROM task_origins WHERE h=?",(old,))
        db.execute("INSERT INTO coexist VALUES(?)",(old,))
        db.execute("INSERT INTO ltx_subtitles VALUES(?,?)",(old,'subtitle'))
        pos=db.execute("SELECT rowid FROM tasks WHERE h=?",(old,)).fetchone()[0]
        req=dict(h=old,tid='',previous='JavDB',src='LTX',code=CODE,
                 link='ed2k://|file|TEST-123.mp4|7360299303|'+'A'*32+'|/')
        for patch in [dict(previous='LTX'),dict(tid='7'),dict(link=req['link'].replace(CODE,'TEST-999')),dict(link=self.payload['magnet'])]:
            with self.assertRaises(bridge.Stop):b.manual_link(dict(req,**patch))
        new=b.manual_link(req)['h']
        self.assertEqual(tuple(db.execute("SELECT rowid,src,phase FROM tasks WHERE h=?",(new,)).fetchone()),(pos,'LTX','queued'))
        self.assertFalse(db.execute('SELECT 1 FROM coexist WHERE h=?',(new,)).fetchone())
        self.assertFalse(db.execute('SELECT 1 FROM thunder_deletions').fetchone())
        self.assertEqual(b.load_page(new,CODE),b.load_page(old,CODE))
        self.assertEqual(db.execute('SELECT url FROM ltx_subtitles WHERE h=?',(new,)).fetchone()[0],'subtitle')
        self.assertEqual(db.execute('SELECT estimate FROM thunder_space WHERE h=?',(new,)).fetchone()[0],7360299303)
        with self.assertRaises(bridge.Stop):b.manual_link(req)

    def test_switch_queued_or_not_yet_offered(self):
        b=self.b
        old=self.submit()['h']
        position=b.db.execute('SELECT rowid FROM tasks WHERE h=?',(old,)).fetchone()[0]
        req=dict(self.payload,replace=old,replaceTid='',magnet='magnet:?xt=urn:btih:'+'2'*40,
                 origin='https://javdb.com/v/Ab_123')
        with b.apply_lock:result=b.enqueue(req)
        self.assertEqual(result['phase'],'queued')
        self.assertEqual(b.db.execute('SELECT rowid FROM tasks WHERE h=?',(result['h'],)).fetchone()[0],position)
        b.db.execute("UPDATE tasks SET phase='waiting' WHERE h=?",(result['h'],))
        req.update(replace=result['h'],magnet='magnet:?xt=urn:btih:'+'3'*40)
        self.assertEqual(b.enqueue(req)['phase'],'waiting')
        self.assertFalse(b.db.execute('SELECT 1 FROM thunder_deletions').fetchone())

    def test_switch_refuses_unconfirmed_offer_or_completed(self):
        b=self.b
        old=self.submit()['h']
        b.db.execute("UPDATE tasks SET phase='waiting'")
        b.db.execute('INSERT INTO thunder_offers SELECT h,nonce FROM thunder_jobs')
        req=dict(self.payload,replace=old,replaceTid='',magnet='magnet:?xt=urn:btih:'+'2'*40,
                 origin='https://javdb.com/v/Ab_123',discardOld=True)
        with self.assertRaises(bridge.Stop):b.enqueue(req)
        b.db.execute('DELETE FROM thunder_offers')
        b.db.execute('UPDATE thunder_jobs SET ready=1')
        with self.assertRaises(bridge.Stop):b.enqueue(req)
        self.assertFalse(b.db.execute('SELECT 1 FROM thunder_deletions').fetchone())

    def test_direct_add_never_revives_retired_link(self):
        b=self.b
        old=self.submit()['h']
        req=dict(self.payload,replace=old,replaceTid='',magnet='magnet:?xt=urn:btih:'+'2'*40,
                 origin='https://javdb.com/v/Ab_123')
        new=b.enqueue(req)['h']
        b.db.execute("UPDATE tasks SET phase='cancelled' WHERE h=?",(new,))
        with self.assertRaisesRegex(bridge.Stop,'之前已经换掉'):
            b.enqueue(self.payload)
        self.assertEqual(b.db.execute("SELECT phase FROM tasks WHERE h=?",(old,)).fetchone()[0],'cancelled')
        # A regular cancellation can still resume its own original claim.
        nonce=b.thunder.row(new)['nonce']
        self.assertEqual(b.enqueue(dict(self.payload,magnet=req['magnet']))['phase'],'queued')
        self.assertEqual(b.thunder.row(new)['nonce'],nonce)

    def test_conflicting_magnet_does_not_retire_active_download(self):
        import time
        b=self.b
        old=self.submit()['h']
        b.db.execute("UPDATE tasks SET phase='waiting'")
        b.db.execute("UPDATE thunder_jobs SET tid='47'")
        b.db.execute("UPDATE thunder_space SET received=987654")
        b.thunder.switch_agent=time.monotonic()
        magnet='magnet:?xt=urn:btih:'+'3'*40
        for hint in ['&dn=TEST-456.mp4','&dn=TEST-123&dn=%5Bexample%5DTEST-999.mp4']:
            with self.assertRaisesRegex(bridge.Stop,'番号不符'):
                b.manual_link(dict(h=old,tid='47',src='LTX',previous='LTX',code=CODE,
                                   link=magnet+hint,discardOld=True))
        self.assertEqual(b.thunder.row(old)['tid'],'47')
        self.assertEqual(b.db.execute('SELECT received FROM thunder_space').fetchone()[0],987654)
        self.assertFalse(b.db.execute('SELECT 1 FROM thunder_deletions').fetchone())
        for code,name in [('ENE-015','550ENE-015-LTX.mp4'),('MIUM-1462','300MIUM-1462'),
                          (CODE,'TEST-0123'),(CODE,'video-001.mp4'),(CODE,'unknown')]:
            self.assertEqual(b.download_link(dict(code=code,magnet=magnet+'&dn='+name),replacement=True)[1],'3'*40)

    def test_delete_is_bound_to_failed_claim(self):
        b=self.b
        t=b.thunder
        h=self.submit()['h']
        row=t.row(h)
        t.queue_delete(b.db,h,row['nonce'],'123',CODE,False)
        request=dict(b.db.execute('SELECT * FROM thunder_deletions').fetchone())
        request['op']='deleteCheck'
        self.assertFalse(t.dispatch(request,None).get('allowed'))
        b.db.execute('DELETE FROM tasks WHERE h=?',(h,))
        self.assertTrue(t.dispatch(request,None)['allowed'])
        for _ in range(2):
            self.assertTrue(t.dispatch(dict(request,op='deleteReceipt',result='deleted'),None)['accepted'])
        self.assertFalse(t.dispatch(request,None).get('allowed'))

    def test_persist_duplicate_cancel_and_done(self):
        task=self.submit()
        h=task['h']
        self.b.lock.close()
        self.b.db.close()
        self.b=self.connect()
        self.payload['page']={'javdb':PAGE['javdb']}
        self.assertEqual(self.submit()['h'],h)
        self.assertEqual(self.b.load_page(h,CODE)['ltx']['title'],'Title A')
        self.assertEqual(self.b.load_page(h,'TEST-124'),{})
        self.b.db.execute("UPDATE tasks SET phase='cancelled' WHERE h=?",(h,))
        self.assertEqual(self.b.load_page(h,CODE),bridge.clean_page(PAGE,CODE))
        self.assertEqual(self.submit()['phase'],'queued')
        self.assertEqual(self.b.load_page(h,CODE),bridge.clean_page(PAGE,CODE))
        self.b.db.execute("UPDATE tasks SET phase='done' WHERE h=?",(h,))
        self.assertEqual(self.b.load_page(h,CODE),bridge.clean_page(PAGE,CODE))

    def test_local_ordinary_preempts_only_unclaimed_ordinary(self):
        self.payload['src']='JavDB'
        h=self.submit()['h']
        folder=self.root/'ordinary'
        folder.mkdir()
        (folder/(CODE+'.mp4')).write_bytes(b'local')
        db=self.b.db
        with patch.dict(os.environ,WATCH_NORMAL_DIR=str(folder),WATCH_STABLE='0'):
            self.b.scan()
            for col,value,reset in [('src','LTX','JavDB'),('phase','waiting','queued')]:
                db.execute('UPDATE tasks SET '+col+'=? WHERE h=?',(value,h))
                self.b.scan()
                self.assertIn('同番号任务占用 1',self.b.watch_info)
                db.execute('UPDATE tasks SET '+col+'=? WHERE h=?',(reset,h))
            db.execute("UPDATE thunder_space SET received=123 WHERE h=?",(h,))
            self.b.scan()
            self.assertIn('同番号任务占用 1',self.b.watch_info)
            db.execute("UPDATE thunder_space SET received=0 WHERE h=?",(h,))
            self.b.thunder.prepare(h,self.root)
            self.b.scan()
            self.assertEqual(db.execute("SELECT phase FROM tasks WHERE h=?",(h,)).fetchone()[0],'skipped')
            self.assertEqual(db.execute("SELECT count(*) FROM tasks WHERE mode='inbox' AND phase='local'").fetchone()[0],1)
            self.assertTrue(self.b.thunder.row(h))

    def test_ltx_srt(self):
        url='https://www.subtitlecat.com/subs/402/TEST-123-zh-CN.srt'
        data=b'1\r\n00:00:36,176 --> 00:00:37,300\r\nHello\r\n'
        for bad in (url+'?x',url.replace('TEST-123','TEST-1234'),url.replace('www.','user@'),
                    url.replace('.com/','.com.evil/'),url.replace('https','http'),url.replace('402','..')):
            self.assertFalse(bridge.ltx_subtitle(bad,CODE))
        for suffix in ('%20V2','-fixed','_CH','.zh','%20%5BZH%5D','-U.ja.whisperjav','%20%28extract%20from%20English%29'):
            self.assertEqual(bridge.ltx_subtitle(url.replace('-zh-CN',suffix+'-zh-CN'),CODE),'zh-Hans')
        for suffix in ('-TEST-234','%2f..','%252f','0','%00','%3F'):
            self.assertFalse(bridge.ltx_subtitle(url.replace('-zh-CN',suffix+'-zh-CN'),CODE))
        for status,body in [(302,data),(200,b'<html>'+data),(200,b'no cues'),(200,data+b'a'*2097152)]:
            with patch('requests.Session.get',return_value=Response(status,body)) as get:
                with self.assertRaises(ValueError):bridge.fetch_srt(url,CODE)
                self.assertFalse(get.call_args.kwargs['allow_redirects'])
        self.payload.update(subtitle=url)
        with patch.object(self.b,'prefetch_subtitle') as start:
            task=self.submit()
            start.assert_called_once_with(task['h'],CODE,url)
        files={}
        with patch('requests.Session.get',return_value=Response(200,data)) as get,patch.object(self.b,'note') as note:
            self.b.add_subtitle(task,CODE+'-LTX',files)
            self.assertEqual(note.call_args.kwargs['level'],'warn')
            self.assertEqual(get.call_count,1)
        name=CODE+'-LTX.zh-Hans.srt'
        self.assertEqual(files[name].read_bytes(),data)
        self.b.db.close()
        self.b.lock.close()
        self.b=self.connect()
        other=self.root/'other.srt'
        other.write_bytes(b'original')
        conflict={name:other}
        self.b.add_subtitle(task,CODE+'-LTX',conflict)
        self.assertEqual(len(conflict),2)
        self.assertEqual(conflict[name].read_bytes(),b'original')
        self.b.add_subtitle(task,CODE+'-LTX',files)
        self.assertEqual(len(files),1)
        self.b.db.execute("UPDATE tasks SET phase='done'")
        self.assertTrue(self.b.db.execute('SELECT 1 FROM ltx_subtitles').fetchone())
        self.b.db.execute("DELETE FROM tasks")
        self.assertFalse(self.b.db.execute('SELECT 1 FROM page_metadata').fetchone())
        self.assertFalse(self.b.db.execute('SELECT 1 FROM ltx_subtitles').fetchone())

    def test_optional_srt_failure(self):
        self.payload['subtitle']='https://www.subtitlecat.com/subs/402/TEST-123-zh-CN.srt'
        with patch.object(self.b,'prefetch_subtitle'):
            task=self.submit()
        with patch('requests.Session.get',side_effect=bridge.requests.Timeout()),patch.object(self.b,'note') as note:
            files={}
            self.b.add_subtitle(task,CODE,files)
            self.assertFalse(files)
            self.assertEqual(note.call_args.kwargs['level'],'warn')

    def test_catwalk_poison_series(self):
        def check(name):
            return self.b.check_title(dict(code='CWPBD-138'),Path(name+'.mp4'))
        title='CWPBD-138 CATWALK POISON 138'
        self.assertEqual(check(title+' Example (Blu-ray) [1080p]'),'CWPBD-138')
        self.assertEqual(check('cwpbd_138 Catwalk Poison 138'),'CWPBD-138')
        for bad in ('CWPBD-139 CATWALK POISON 138','CWPBD-138 CATWALK POISON 139',
                    'CWPBD-138 POISON 138','CATWALK POISON 138',title+' XYZ-987',
                    title+'-CD2',title+' CWPBD-139',title+'0'):
            with self.subTest(name=bad),self.assertRaises(bridge.Stop):check(bad)

    def test_javdb_editions(self):
        for i,(code,name) in enumerate([('CWPBD-99','CWPBD-099-C-4K.60帧.mp4'),
                ('MKBD-S77','av4ch.com@MKBD-S77.iso'),('SKY-247','SKY-247 黄金天使 Vol.22 中文标题.mp4'),
                ('HEYDOUGA-4030-865','HEYDOUGA-4030-865.mp4')]):
            uri=f'ed2k://|file|{name}|22222222222|'+str(i)*32+'|/'
            out=self.b.enqueue(dict(code=code,ed2k=uri,src='JavDB'))
            self.assertEqual(out['phase'],'queued')
            self.b.check_title(dict(code=code),Path(name))
        for bad in ('CWPBD-990.mp4','CWPBD-099 XXX-123.mp4','CWPBD-099-CD2.mp4'):
            with self.assertRaises(bridge.Stop):self.b.check_title(dict(code='CWPBD-99'),Path(bad))
        f=self.root/'disc.iso'
        f.write_bytes(bytes(32768)+b'XCD001'+bytes(3000))
        self.assertFalse(bridge.disc_header(f))
        with f.open('ab') as stream:stream.write(b'BDMV')
        self.assertTrue(bridge.disc_header(f))

    def test_validation(self):
        plots=bridge.clean_page(dict(ltx=dict(code=CODE,plot='LTXLib 影片資料庫'),
                                     javdb=dict(code=CODE,plot='Original synopsis')),CODE)
        self.assertEqual(bridge.page_fields(plots)[0]['plot'],'Original synopsis')
        bad=dict(code=CODE,title='TEST-124 Wrong',maker='producer')
        self.assertEqual(bridge.clean_page({'ltx':bad,'javdb':PAGE['javdb']},CODE),{'javdb':PAGE['javdb']})
        for item in (None,{},[],{'code':'TEST-1234','title':'wrong'},dict(code=CODE,actors=[{},None],
                plot='<html>bad</html>',date='2024-02-30',runtime=True,cookie='private',director='\ud800',
                label='4K',series='ltx',genres=['LTX破解','4K','UHD'],title='https://example.org')):
            self.assertEqual(bridge.clean_page({'ltx':item},CODE),{})
        for url in ('http://127.0.0.1/a.jpg',LTX+'?token=1',LTX+'/../a.jpg',LTX.replace('org/','org.evil/'),
                    JDB.replace('c0.','admin@c0.'),JDB.replace('/covers/','/private/'),LTX+'#x.jpg'):
            self.assertFalse(bridge.page_cover(url))
        self.assertEqual(bridge.clean_page({'ltx':dict(code='FC2-PPV-123456',title='Test')},'FC2-123456')
                         ['ltx']['title'],'Test')

    def test_small_landscape_cover(self):
        for size,ok in [((276,156),True),((128,72),False)]:
            data=io.BytesIO()
            Image.new('RGB',size,'white').save(data,'JPEG')
            with patch('bridge.requests.get',return_value=Response(content=data.getvalue())):
                self.assertEqual(bridge.render_page(self.root,CODE,dict(javdb=PAGE['javdb'])),ok)

    def test_artwork_priority_dedup_and_redirect(self):
        with patch('bridge.requests.get',side_effect=[Response(302),Response()]) as get:
            self.assertTrue(bridge.render_page(self.root,CODE,PAGE))
            self.assertEqual([c.args[0] for c in get.call_args_list],[LTX,JDB])
            for c in get.call_args_list:
                self.assertFalse(c.kwargs['allow_redirects'])
                self.assertNotIn('cookies',c.kwargs)
        with patch('bridge.requests.get',return_value=Response(content=b'not an image')) as get:
            self.assertFalse(bridge.render_page(self.root,CODE,dict(PAGE,ltx=dict(PAGE['ltx'],cover=JDB))))
            get.assert_called_once()
        large=Response()
        large.headers['Content-Length']=str(17*2**20)
        with patch('bridge.requests.get',return_value=large):
            self.assertFalse(bridge.render_page(self.root,CODE,dict(ltx=PAGE['ltx'])))

    def test_real_renderer_skip_search_retry_and_cache(self):
        # The child runs the deployed entrypoint. Intercept HTTP in that child
        # before imports, without exposing a network server or a real cookie.
        task=self.submit()
        (self.root/'sitecustomize.py').write_text("""
import os,requests,io
from PIL import Image
from pathlib import Path
def fixture(session,method,url,**kw):
    assert 'JAVDB_COOKIE' not in os.environ
    assert method.upper()=='GET' and url=="""+repr(LTX)+"""
    Path('once').touch(exist_ok=False)
    img=io.BytesIO()
    Image.new('RGB',(640,320),'white').save(img,'JPEG')
    r=requests.Response()
    r.status_code=200
    r._content=img.getvalue()
    r._content_consumed=True
    return r
requests.sessions.Session.request=fixture
""")
        paths=[str(self.root),*(str(Path(p).resolve()) for p in os.environ.get('PYTHONPATH','').split(os.pathsep))]
        with patch.dict(os.environ,PYTHONPATH=os.pathsep.join(paths)):
            d=self.b.scrape(task)
        self.assertTrue((d/'once').exists())
        self.assertIn('网页资料',self.b.last_scrape)
        events=[x[0] for x in self.b.db.execute('SELECT detail FROM events WHERE h=?',(task['h'],))]
        self.assertTrue(any('标题来自 LTX' in m and '日期来自 JavDB' in m for m in events))
        self.assertTrue(any('封面请求 1 次（LTX）' in m for m in events))
        meta=ElementTree.parse(d/'movie.nfo')
        self.assertEqual(meta.findtext('title'),CODE+' Title A')
        self.assertEqual(meta.findtext('actor/name'),'Actor A')
        self.assertEqual(meta.findtext('premiered'),'2024-02-29')
        self.assertEqual(meta.findtext('runtime'),'96')
        self.assertEqual([n.text for n in meta.findall('tag')],['A'])
        self.assertNotEqual((d/'thumb.jpg').read_bytes(),(d/'fanart.jpg').read_bytes())
        with patch('bridge.subprocess.run',side_effect=AssertionError('repeated scrape')):
            self.assertEqual(self.b.scrape(task),d)
            (d/'ready').unlink()
            self.b.store_page(task['h'],CODE,{'ltx':dict(code=CODE,title='New title')})
            self.assertEqual(self.b.scrape(task),d)
            self.assertEqual(ElementTree.parse(d/'movie.nfo').findtext('title'),CODE+' New title')
            self.assertEqual(self.b.cache_hits,1)

    def test_delayed_art_preserves_existing_files(self):
        task=self.submit()
        h=task['h']
        task['mode']='new'
        dest=self.b.target(task)
        dest.mkdir()
        with patch('bridge.requests.get',return_value=Response(403)):
            self.assertIsNone(bridge.render_page(dest,CODE,PAGE,allow_text=True))
        self.assertTrue(self.b.valid_text(task,dest))
        nfo=(dest/'movie.nfo').read_bytes()
        (dest/'poster.jpg').write_bytes(b'user poster')
        (dest/'.bridge').write_text('foreign')
        self.b.db.execute("UPDATE tasks SET mode='new',phase='done' WHERE h=?",(h,))
        self.b.db.execute("INSERT INTO pending_artwork VALUES(?,0,0)",(h,))
        def render(cmd,**kw):
            for name in bridge.ART[1:]:(Path(kw['cwd'])/name).write_bytes(b'image')
            return subprocess.CompletedProcess(cmd,0)
        with patch('bridge.subprocess.run',side_effect=render) as run,patch.object(self.b,'emby') as notify:
            self.b.retry_artwork()
            run.assert_not_called()
            (dest/'.bridge').write_text(h)
            self.b.db.execute('UPDATE pending_artwork SET due=0')
            self.b.retry_artwork()
            notify.assert_called_once()
        self.assertFalse(self.b.pending_art(task))
        self.assertEqual((dest/'movie.nfo').read_bytes(),nfo)
        self.assertEqual((dest/'poster.jpg').read_bytes(),b'user poster')
        self.assertEqual((dest/'thumb.jpg').read_bytes(),b'image')

    def test_background_art_does_not_lock_or_publish_after_replacement(self):
        from threading import Event
        task=self.submit()
        h=task['h']
        dest=self.b.target(task)
        dest.mkdir()
        (dest/'.bridge').write_text(h)
        (dest/'movie.nfo').write_text('<movie><id>'+CODE+'</id><title>Movie</title></movie>')
        db=self.b.db
        db.execute("UPDATE tasks SET mode='new',phase='done' WHERE h=?",(h,))
        db.execute("INSERT INTO pending_artwork VALUES(?,0,0)",(h,))
        entered,release=Event(),Event()
        def render(cmd,**kw):
            entered.set()
            release.wait(4)
            for name in bridge.ART[1:]:(Path(kw['cwd'])/name).write_bytes(b'image')
            return subprocess.CompletedProcess(cmd,0)
        with patch('bridge.subprocess.run',side_effect=render) as run,patch.object(self.b,'emby') as notify:
            with self.b.apply_lock:self.b.start_artwork()
            worker=self.b.art_worker
            try:
                self.assertTrue(entered.wait(2))
                self.assertTrue(self.b.apply_lock.acquire(timeout=0.5))
                try:
                    self.b.start_artwork()
                    self.assertIs(self.b.art_worker,worker)
                    db.execute("INSERT INTO tasks VALUES('other',?,'LTX','new','waiting','')",(CODE,))
                    db.execute("INSERT INTO replacements VALUES('other',?,'','')",(str(dest),))
                finally:self.b.apply_lock.release()
            finally:
                release.set()
                worker.join(3)
            self.assertFalse(worker.is_alive())
            run.assert_called_once()
            notify.assert_not_called()
        self.assertFalse((dest/'poster.jpg').exists())
        db.execute("DELETE FROM tasks WHERE h=?",(h,))
        self.assertIsNone(db.execute('SELECT 1 FROM pending_artwork').fetchone())

    def test_art_rejects_foreign_and_empty_files(self):
        poster=self.root/'poster.jpg'
        poster.touch()
        with self.assertRaises(bridge.Stop):self.b.missing_artwork(self.root)
        poster.unlink()
        poster.symlink_to(self.root/'missing')
        with self.assertRaises(bridge.Stop):self.b.missing_artwork(self.root)
        self.assertTrue(poster.is_symlink())

    def test_live_progress_during_publication_turn(self):
        import panel
        h=self.submit()['h']
        db=self.b.db
        db.execute("UPDATE tasks SET phase='waiting' WHERE h=?",(h,))
        self.b.progress[h]=dict(detail='NAS 正在从共享 SSD 顺序写入',pct=49)
        self.b.thunder.last=__import__('time').monotonic()
        def live():return panel.live(self.b,bridge.env)['tasks'][0]['progress']
        db.execute("UPDATE thunder_jobs SET pct=78,detail='NAS 正在从共享 SSD 顺序写入' WHERE h=?",(h,))
        self.assertEqual(live()['pct'],78)
        db.execute("UPDATE thunder_jobs SET pct=100,ready=1 WHERE h=?",(h,))
        self.assertEqual(live()['pct'],100)
        self.b.progress[h]=dict(detail='刮削中')
        self.assertEqual(live()['detail'],'刮削中')

    def test_segment_cleanup_uses_pinned_receipt(self):
        import json
        task=dict(self.submit(),phase='waiting',mode='new')
        paths=[self.root/('TEST-123_%s.mp4'%i) for i in (1,2)]
        entries={p.name:str(i) for i,p in enumerate(paths)}
        probe=dict(streams=[dict(codec_type='video',codec_name='h264',width=1920,height=1080,duration=20),
                            dict(codec_type='audio')],format=dict(duration=20))
        run=self.b.thunder.separate_mp4
        with patch('subprocess.check_output',return_value=json.dumps(probe)) as ff:
            self.assertEqual(run(task,paths,entries,bridge.Stop),paths[0])
            self.b.db.execute('INSERT INTO qb_manifest VALUES(?,?)',(task['h'],json.dumps(self.b.download_bundle)))
            task['phase']='cleanup'
            self.assertEqual(run(task,paths,entries,bridge.Stop),paths[0])
            self.assertEqual(ff.call_count,2)
            with self.assertRaises(ValueError):run(task,paths,dict(entries,extra='bad'),bridge.Stop)
            with self.assertRaises(ValueError):run(task,paths[::-1],entries,bridge.Stop)

    def test_all_segments_required(self):
        import json
        task=self.submit()
        h=task['h']
        dest=self.b.target(task)
        dest.mkdir()
        (dest/'.bridge').write_text(h)
        main=CODE+'-LTX.mp4'
        other=CODE+'-LTX - Segment 02.mp4'
        files={main:['a.mp4',100],other:['b.mp4',20]}
        for name in files:(dest/name).write_bytes(b'123')
        db=self.b.db
        db.execute("UPDATE tasks SET phase='indexing' WHERE h=?",(h,))
        db.execute('INSERT INTO qb_manifest VALUES(?,?)',(h,json.dumps(dict(segments=files,entries={'a.mp4':'a','b.mp4':'b'}))))
        db.execute('INSERT INTO qb_copies VALUES(?,?,?,?)',(h,main,self.b.identity(dest/main),'a'))
        db.execute('INSERT INTO segment_copies VALUES(?,?,?,?)',(h,other,'b',self.b.identity(dest/other)))
        sources=[dict(Path='/movies/'+dest.name+'/'+k,Size=3,RunTimeTicks=v[1]*10000000) for k,v in files.items()]
        rows=[dict(Id='1',MediaSources=sources[:1])]
        self.b.search_items=lambda *args:rows
        self.assertFalse(self.b.verify_item(h)['indexed'])
        rows.append(dict(Id='2',MediaSources=[dict(sources[1],Size=0)]))
        self.assertFalse(self.b.verify_item(h)['indexed'])
        rows[1]['MediaSources']=[dict(sources[1],Path=str(dest/other))]
        self.assertTrue(self.b.verify_item(h)['indexed'])
        rows[1]['MediaSources']=[dict(sources[1],RunTimeTicks=None)]
        self.assertFalse(self.b.verify_item(h)['indexed'])
        rows[1]['MediaSources']=[sources[1]]
        self.assertTrue(self.b.verify_item(h)['indexed'])
        (dest/other).unlink()
        with self.assertRaises(bridge.Stop):self.b.verify_item(h)

    def test_late_index_needs_verification_and_backs_off(self):
        h=self.submit()['h']
        db=self.b.db
        error='Emby 收录核对超时，保留现有文件，请检查媒体库后重试'
        db.execute("UPDATE tasks SET phase='indexing',error=? WHERE h=?",(error,h))
        db.execute('INSERT INTO index_wait VALUES(?,?,?,?)',(h,100,1500,2))
        with patch('bridge.time.time',return_value=3000) as clock,patch.object(self.b,'verify_item') as verify:
            verify.return_value=dict(indexed=False,present=True)
            self.b.reconcile_late_index()
            self.b.reconcile_late_index()
            verify.assert_called_once_with(h)
            self.assertEqual(db.execute('SELECT error FROM tasks WHERE h=?',(h,)).fetchone()[0],error)
            clock.return_value=3901
            verify.return_value=dict(indexed=True,id='23')
            self.b.reconcile_late_index()
            self.assertEqual(tuple(db.execute('SELECT phase,error FROM tasks WHERE h=?',(h,)).fetchone()),('indexing',''))

    def test_index_search_dedup_and_full_rechecks(self):
        task=self.submit()
        task['phase']='indexing'
        h=task['h']
        queries=[]
        class Empty:
            def json(self):return {'Items':[]}
        def emby(path,params):
            queries.append(params['SearchTerm'])
            return Empty()
        self.b.emby=emby
        def verify(h,primary_only=False):
            list(self.b.search_items(CODE,'Path',primary_only))
            return dict(indexed=False,present=False)
        self.b.verify_item=verify
        with patch('bridge.time.time',return_value=1000) as now:
            for sec in (0,10,20,30,40,50,60,70,80):
                now.return_value=1000+sec
                self.b.indexed_or_wait(task,self.root)
            self.assertEqual(len(queries),15)
            self.assertEqual(queries.count(CODE),9)
            self.assertEqual(queries.count('TEST123'),2)
            self.b.db.execute("UPDATE index_wait SET due=0 WHERE h=?",(h,))
            with patch.object(self.b,'notify_library') as notify:
                self.b.indexed_or_wait(task,self.root)
                notify.assert_called_once()
            self.assertEqual(queries.count('TEST123'),3)
            self.b.db.execute("UPDATE index_wait SET due=0,tries=2 WHERE h=?",(h,))
            for sec in (0,10,60,70):
                now.return_value=1100+sec
                self.b.indexed_or_wait(task,self.root)
            self.assertEqual(queries.count('TEST123'),5)
            self.b.verify_item=lambda h,quick:dict(indexed=True,id='1')
            self.assertTrue(self.b.indexed_or_wait(task,self.root)['indexed'])
            self.assertNotIn(h,self.b.index_full_due)

    def test_incomplete_and_failed_cover_keep_existing_flow(self):
        self.payload['src']='JavDB'
        task=self.submit()
        def fallback(cmd,**kw):
            self.assertEqual(kw['env']['BRIDGE_BADGE'],'JavDB')
            if '--render-page' in cmd:raise subprocess.TimeoutExpired(cmd,22)
            self.assertTrue(cmd[1].endswith('scrape_cli.py'))
            for name in bridge.ART[1:]:(kw['cwd']/name).write_bytes(b'test')
            (kw['cwd']/'movie.nfo').write_text('<movie><id>TEST-123</id><title>old</title><actor><name>B</name></actor><studio>S</studio></movie>')
            return subprocess.CompletedProcess(cmd,0)
        with patch.dict(os.environ,CACHE_DAYS='0'),patch('bridge.subprocess.run',side_effect=fallback) as run:
            d=self.b.scrape(task)
            self.assertEqual(run.call_count,2)
            meta=ElementTree.parse(d/'movie.nfo')
            self.assertEqual(meta.findtext('title'),CODE+' Title A')
            self.assertEqual(meta.findtext('actor/name'),'Actor A')
            self.assertEqual(meta.findtext('studio'),'S')
            (d/'ready').unlink()
            # Exercise a task with no historical page to merge.
            self.b.db.execute('DELETE FROM page_metadata WHERE h=?',(task['h'],))
            self.b.store_page(task['h'],CODE,{'ltx':dict(code=CODE,title='Partial')})
            self.b.scrape(task)
            self.assertEqual(run.call_count,3)
            self.assertEqual(ElementTree.parse(d/'movie.nfo').findtext('title'),CODE+' Partial')


if __name__=='__main__':unittest.main()
