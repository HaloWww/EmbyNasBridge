"""SMB workflow uses the real NAS reservation, copy and restart paths."""
import os, sqlite3, tempfile, threading, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import thunder

@unittest.skipUnless(hasattr(os,'posix_fallocate'),'Linux project-quota worker')
class SharedDiskTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name).resolve()
        self.share=root/'Downloads'
        self.share.mkdir()
        self.dest=root/'library'
        self.dest.mkdir()
        self.app=SimpleNamespace(state=root,ssd=root,db=sqlite3.connect(':memory:',isolation_level=None),wake=threading.Event())
        self.addCleanup(self.app.db.close)
        self.app.db.row_factory=sqlite3.Row
        self.app.db.execute('CREATE TABLE tasks(h TEXT PRIMARY KEY,phase TEXT,error TEXT)')
        self.cfg=dict(THUNDER_LEGACY_HOLDS='yes',THUNDER_SMB_ROOT=str(self.share),RESERVE_GIB='0',SSD_RESERVE_GIB='0')
        self.t=thunder.Thunder(self.app,self.cfg)
        self.h='a'*40
        (root/'thunder.key').write_text('0'*64)
        self.t.key='0'*64
        self.add(self.h)
        self.data=b'video123'*2048

    def add(self,h):
        self.app.db.execute("INSERT INTO tasks VALUES(?,'waiting','')",(h,))
        self.t.assign(h,estimate=4096)
        self.t.prepare(h,self.dest)

    def test_completed_resolution_pair(self):
        import json,time
        db=self.app.db
        db.execute("ALTER TABLE tasks ADD COLUMN code TEXT")
        msg='错误：未找到唯一可回传的完整主视频，请检查文件列表'
        db.execute("UPDATE tasks SET code='041916-140',error=?",(msg,))
        db.execute("UPDATE thunder_jobs SET tid='44',detail=?",(msg,))
        folder=self.share/self.h
        folder.mkdir()
        for height in (720,1080):
            (folder/f'041916-140-carib-{height}p.mp4').write_bytes(b'a'*height)
        nonce=self.t.row(self.h)['nonce']
        self.assertFalse(self.t.retry_variants(self.h))
        db.execute("INSERT INTO thunder_failure_observations VALUES(?,?,'44','active-error','done',1800,1)",(self.h,nonce))
        def probe(cmd,**kw):
            height=int(os.readlink(cmd[-1]).split('-')[-1].split('p')[0])
            return json.dumps(dict(streams=[dict(height=height,width=height*16//9,duration=1850)],format=dict(duration=1850)))
        with patch('subprocess.check_output',probe),patch.object(self.t,'compare_editions'):
            self.assertTrue(self.t.retry_variants(self.h))
        self.assertEqual(json.loads(self.t.row(self.h)['files'])[0]['size'],1080)
        req=dict(db.execute('SELECT * FROM thunder_variants').fetchone(),op='deleteCheck',switchDelete=True)
        self.assertFalse(self.t.deletion(req))
        db.execute("UPDATE tasks SET phase='cleanup'")
        db.execute("UPDATE thunder_jobs SET ready=1")
        db.execute("UPDATE thunder_source SET authorized=?",(int(time.time()),))
        self.assertTrue(self.t.deletion(req)['wholeTask'])
        (folder/'other.mp4').touch()
        self.assertFalse(self.t.deletion(req))
        (folder/'other.mp4').unlink()
        self.assertFalse(self.t.deletion(dict(req,switchDelete=False)))
        self.assertEqual(db.execute('SELECT ack FROM thunder_source').fetchone()[0],0)
        for f in folder.iterdir():f.unlink()
        receipt=dict(req,op='deleteReceipt',result='deleted')
        self.assertTrue(self.t.deletion(receipt)['accepted'])
        self.assertEqual(db.execute('SELECT ack FROM thunder_source').fetchone()[0],1)
        self.assertFalse(self.t.deletion(req))

    def test_original_link_retry(self):
        db=self.app.db
        folder=self.share/self.h
        folder.mkdir()
        for msg,uri in [(thunder.EMPTY_ED2K,'ed2k://fixture'),(thunder.EMPTY_MAGNET,'')]:
            db.execute("UPDATE tasks SET phase='waiting',error=?",(msg,))
            db.execute("UPDATE thunder_jobs SET tid='44',detail=?",(msg,))
            db.execute("UPDATE thunder_source SET uri=?",(uri,))
            old=self.t.row(self.h)['nonce']
            self.assertFalse(self.t.retry_empty(self.h,'43'))
            residue=folder/'file.xlemule.cfg'
            residue.write_bytes(b'x')
            self.assertFalse(self.t.retry_empty(self.h,'44'))
            residue.unlink()
            if uri:residue.touch()
            self.assertTrue(self.t.retry_empty(self.h,'44'))
            self.assertFalse(self.t.retry_empty(self.h,'44'))
            self.assertNotEqual(old,self.t.row(self.h)['nonce'])
            self.assertEqual(db.execute("SELECT uri FROM thunder_source").fetchone()[0],uri)
            self.assertTrue(self.t.creation_clear(self.h))
            if uri:
                residue.write_bytes(b'x')
                self.assertFalse(self.t.creation_clear(self.h))
                residue.unlink()

    def test_empty_retry_requires_unstarted_task_and_no_media(self):
        folder=self.share/self.h
        folder.mkdir()
        (folder/(self.h+'.torrent')).write_bytes(b'fixture')
        msg='错误：迅雷报告磁力下载失败，请检查迅雷中的任务详情'
        db=self.app.db
        db.execute("UPDATE tasks SET error=?",(msg,))
        db.execute("UPDATE thunder_jobs SET tid='44',detail=?",(msg,))
        old=self.t.row(self.h)['nonce']
        media=folder/'movie.mp4.xltd'
        media.write_bytes(b'x')
        self.assertFalse(self.t.requeue_empty_magnet(self.h))
        self.assertEqual(media.read_bytes(),b'x')
        media.unlink()
        db.execute("UPDATE thunder_space SET received=1")
        self.assertFalse(self.t.requeue_empty_magnet(self.h))
        db.execute("UPDATE thunder_space SET received=0")
        self.assertTrue(self.t.requeue_empty_magnet(self.h))
        self.assertNotEqual(old,self.t.row(self.h)['nonce'])
        self.assertFalse(self.t.requeue_empty_magnet(self.h))
        self.assertTrue((folder/(self.h+'.torrent')).exists())

    def poll(self):
        return self.t.dispatch(dict(op='poll',many=True,createV1=True),None)['jobs']

    def finish(self,job):
        job=dict(job,tid=str(int(job['h'][0],16)+1))
        self.t.dispatch(dict(job,op='progress',pct=99),None)
        self.t.dispatch(dict(job,op='finish'),None)
        (self.share/job['h']/'clip.mp4').write_bytes(self.data)
        return dict(job,op='plan',native=True,files=[dict(name='clip.mp4',size=len(self.data))])

    def test_preallocated_bt_with_nested_extras(self):
        folder=self.share/self.h/'movie'
        (folder/'ads').mkdir(parents=True)
        part=folder/'movie.mp4.bt.xltd'
        size=16*2**20
        with part.open('wb') as out:os.posix_fallocate(out.fileno(),0,size)
        self.assertEqual(self.t.outstanding(self.h,size+1024,0),size+1024)
        (folder/(self.h.upper()+'.torrent')).write_bytes(b'torrent')
        self.assertEqual(self.t.outstanding(self.h,size+1024,0),1024)
        (folder/'ads'/'alias').symlink_to(part)
        self.assertEqual(self.t.outstanding(self.h,size+1024,0),size+1024)

    def test_preallocated_download_not_charged_twice(self):
        size=32*2**20
        folder=self.share/self.h/'bt'
        folder.mkdir(parents=True)
        f=folder/'movie.mp4.xltd'
        with f.open('wb') as out:
            out.truncate(size)
            self.assertEqual(self.t.outstanding(self.h,size,123),size-123)
            os.posix_fallocate(out.fileno(),0,size)
        self.assertEqual(self.t.outstanding(self.h,size,123),0)
        self.assertEqual(self.t.outstanding(self.h,size+1,123),size+1-123)
        self.app.db.execute("UPDATE thunder_jobs SET tid='12' WHERE h=?",(self.h,))
        self.app.db.execute("UPDATE thunder_space SET estimate=?,received=123 WHERE h=?",(size,self.h))
        other='b'*40
        self.add(other)
        needed=self.t.hold_size(4096)
        self.t.local_free=lambda:needed
        self.assertEqual(self.t.reservations(dict(free=needed),1)['wanted'],{other:needed})
        self.t.local_free=lambda:needed-1
        self.assertEqual(self.t.reservations(dict(free=needed),2)['wanted'],{})
        (folder/'alias').symlink_to(f)
        self.assertEqual(self.t.outstanding(self.h,size,123),size-123)

    def test_space_backfill_never_borrows_started_or_ambiguous_slots(self):
        db=self.app.db
        for c in 'bcdef1':self.add(c*40)
        db.execute("UPDATE tasks SET phase='queued' WHERE h IN (?,?)",('f'*40,'1'*40))
        db.execute('UPDATE thunder_space SET estimate=?',(9*2**30,))
        db.execute('UPDATE thunder_space SET estimate=? WHERE h=?',(2**29,'1'*40))
        budget=self.t.hold_size(2**29)
        # One unacknowledged 9 GiB offer must still count against free space.
        offered=self.t.hold_size(9*2**30)
        self.t.local_free=lambda:budget+offered
        now=thunder.time.monotonic()
        self.t.last=now
        # Ambiguous old recipients, durable offers, pauses and in-flight leases
        # must stay waiting, even with no TID or bytes acknowledged yet.
        (self.share/('e'*40)).mkdir()
        db.execute('INSERT INTO thunder_offers SELECT h,nonce FROM thunder_jobs WHERE h=?',('d'*40,))
        self.t.leases['c'*40]=('lease',now+45)
        self.t.offer='b'*40
        self.t.local_reservations(now)
        self.assertEqual(self.t.admissions(5),(4,'1'*40,True))
        self.assertEqual({r[0] for r in db.execute("SELECT h FROM tasks WHERE phase='queued'")},{'a'*40,'f'*40,'1'*40})
        self.assertEqual(self.t.slot_count(),4)
        db.execute("UPDATE tasks SET phase='waiting' WHERE h=?",('1'*40,))
        # Don't actually allocate a large file in this regression test.
        self.assertEqual(self.t.reservations(dict(free=budget+offered),now)['wanted'],{'1'*40:budget})
        self.assertEqual(self.t.admissions(5),(5,None,False))
        db.execute("UPDATE tasks SET phase='queued' WHERE h=?",('1'*40,))
        db.execute("UPDATE tasks SET phase='waiting' WHERE h=?",('a'*40,))
        self.t.local_free=lambda:budget+offered-1
        self.t.local_reservations(now)
        self.assertEqual(self.t.admissions(5),(5,None,False))

    def test_no_space_backfill_for_stale_plan_or_lost_offer_or_offline_agent(self):
        other='b'*40
        self.add(other)
        db=self.app.db
        db.execute("UPDATE tasks SET phase='queued' WHERE h=?",(other,))
        needed=self.t.hold_size(4096)
        db.execute('UPDATE thunder_space SET estimate=? WHERE h=?',(2**30,self.h))
        self.t.local_free=lambda:needed
        now=thunder.time.monotonic()
        self.t.local_reservations(now)
        self.assertEqual(self.t.admissions(1),(1,None,False))
        self.t.last=now
        self.t.local_reservations(now-20)
        self.assertEqual(self.t.admissions(1),(1,None,False))
        self.t.local_reservations(now)
        db.execute('INSERT INTO thunder_offers SELECT h,nonce FROM thunder_jobs WHERE h=?',(self.h,))
        self.assertEqual(self.t.admissions(1),(1,None,False))

    def test_handoff_cannot_charge_twice_or_offer_space_to_another_job(self):
        budget=self.t.hold_size(4096)
        self.t.local_free=lambda:budget
        self.t.local_reservations(thunder.time.monotonic())
        hold=self.share/'.bridge-space'/(self.h+'.hold')
        self.assertEqual(hold.stat().st_size,budget)
        self.t.local_free=lambda:0
        first,=self.poll()
        self.assertFalse(hold.exists())
        self.add('b'*40)
        self.t.local_free=lambda:budget
        again,=self.poll()
        self.assertEqual(again['nonce'],first['nonce'])
        self.assertFalse(hold.exists())

    def test_creation_guard_survives_restart_and_rejects_old_agent(self):
        self.assertFalse(self.t.dispatch(dict(op='poll',many=True),None)['jobs'])
        job,=self.poll()
        self.assertTrue(job['createOnce'])
        check=dict(job,op='createCheck')
        self.assertTrue(self.t.dispatch(check,None)['allowed'])
        self.assertFalse(self.t.dispatch(check,None))
        self.t=thunder.Thunder(self.app,self.cfg)
        self.assertFalse(self.t.dispatch(check,None))
        self.t.dispatch(dict(job,op='progress',tid='77',pct=0),None)
        with self.assertRaises(ValueError):self.t.dispatch(check,None)
        self.assertEqual(self.poll()[0]['tid'],'77')

    def test_prior_claim_and_download_residue(self):
        db=self.app.db
        db.execute('INSERT INTO thunder_offers VALUES(?,?)',(self.h,'c'*32))
        job,=self.poll()
        self.assertEqual(job['previousClaims'],['c'*32])
        file=self.share/self.h/'sample.mp4.emule.xltd'
        file.write_bytes(b'keep')
        check=dict(job,op='createCheck')
        self.assertTrue(self.t.dispatch(check,None)['residue'])
        self.assertEqual(file.read_bytes(),b'keep')
        file.unlink()
        self.assertTrue(self.t.dispatch(check,None)['allowed'])
        self.t.dispatch(dict(job,op='error',reason='storage'),None)
        self.assertFalse(db.execute('SELECT 1 FROM thunder_creations').fetchone())

    def test_unconfirmed_creation_expires_retaining_permit_and_accepts_late_id(self):
        db=self.app.db
        job,=self.poll()
        check=dict(job,op='createCheck')
        self.assertTrue(self.t.dispatch(check,None)['allowed'])
        db.execute('UPDATE thunder_creations SET stamp=stamp-61')
        # A lost reply must free the lane even without a second createCheck.
        self.t=thunder.Thunder(self.app,self.cfg)
        self.assertFalse(self.poll())
        self.assertEqual(self.t.slot_count(),0)
        self.assertEqual(db.execute('SELECT error FROM tasks').fetchone()[0],thunder.CREATE_PENDING)
        self.assertEqual(db.execute('SELECT nonce FROM thunder_creations').fetchone()[0],job['nonce'])
        ack=dict(job,op='progress',tid='42',pct=8,received=325)
        for invalid in [dict(nonce='e'*32),dict(tid=''),dict(pct=None),dict(op='finish')]:
            with self.assertRaises(ValueError):self.t.dispatch(dict(ack,**invalid),None)
        self.assertEqual(self.t.slot_count(),0)
        self.t.dispatch(ack,None)
        self.assertEqual(self.t.slot_count(),1)
        self.assertEqual(self.poll()[0]['tid'],'42')
        self.assertEqual(db.execute('SELECT received FROM thunder_space').fetchone()[0],325)
        with self.assertRaises(ValueError):self.t.dispatch(check,None)

    def test_pending_retry_never_creates_twice_or_revives_cancelled(self):
        db=self.app.db
        job,=self.poll()
        check=dict(job,op='createCheck')
        self.assertTrue(self.t.dispatch(check,None)['allowed'])
        db.execute('UPDATE thunder_creations SET stamp=stamp-61')
        self.assertFalse(self.t.dispatch(check,None))
        self.assertEqual(self.t.slot_count(),0)
        self.t.retry(self.h)
        db.execute("UPDATE tasks SET error=''")
        self.assertEqual(self.poll()[0]['nonce'],job['nonce'])
        self.assertFalse(self.t.dispatch(check,None))
        self.t.dispatch(dict(job,op='error',reason='pending'),None)
        db.execute("UPDATE tasks SET phase='cancelled'")
        with self.assertRaises(ValueError):self.t.dispatch(dict(job,op='progress',tid='99',pct=0),None)
        self.assertFalse(self.t.row(self.h)['tid'])
        self.assertEqual(db.execute('SELECT count(*) FROM thunder_creations').fetchone()[0],1)

    def test_late_storage_rejection_allows_explicit_retry(self):
        db=self.app.db
        job,=self.poll()
        check=dict(job,op='createCheck')
        self.assertTrue(self.t.dispatch(check,None)['allowed'])
        db.execute('UPDATE thunder_creations SET stamp=stamp-61')
        self.assertFalse(self.poll())
        self.t.dispatch(dict(job,op='error',reason='storage'),None)
        self.assertIn('无法创建下载目录',db.execute('SELECT error FROM tasks').fetchone()[0])
        self.assertFalse(db.execute('SELECT 1 FROM thunder_creations').fetchone())
        self.t.retry(self.h)
        db.execute("UPDATE tasks SET error=''")
        self.assertTrue(self.t.dispatch(check,None)['allowed'])

    def test_accepted_is_not_running(self):
        job,=self.poll()
        for active,paused,msg in [(False,False,'迅雷已接单，等待开始下载'),
                                  (True,False,'迅雷下载中'),(False,True,'迅雷已暂停，保留下载进度')]:
            self.t.dispatch(dict(job,op='progress',tid='44',pct=0,received=0,active=active,paused=paused),None)
            self.assertEqual(self.t.row(self.h)['detail'],msg)

    def test_native_allocation_no_holds_or_size_gate(self):
        self.cfg.pop('THUNDER_LEGACY_HOLDS')
        self.t=thunder.Thunder(self.app,self.cfg)
        self.assertTrue(self.t.native_allocation)
        self.t.local_free=lambda:self.fail('unexpected space check')
        self.t.local_reservations=lambda now:self.fail('unexpected reservation')
        self.app.db.execute("UPDATE thunder_jobs SET detail='迅雷下载盘可用空间不足，等待释放'")
        bad='b'*40
        self.add(bad)
        (self.share/bad).symlink_to(self.dest)
        job,=self.poll()
        self.assertEqual(job['h'],self.h)
        self.assertTrue((self.share/self.h).is_dir())
        self.assertFalse((self.share/'.bridge-space').exists())
        self.assertEqual(self.poll()[0]['nonce'],job['nonce'])
        self.assertEqual(self.app.db.execute('SELECT count(*) FROM thunder_offers').fetchone()[0],1)
        self.assertEqual(self.app.db.execute('SELECT detail FROM thunder_jobs WHERE h=?',(self.h,)).fetchone()[0],'等待迅雷接单')

    def test_five_jobs_completion_order_and_no_http(self):
        self.cfg.pop('THUNDER_LEGACY_HOLDS')
        self.t=thunder.Thunder(self.app,self.cfg)
        for c in 'bcde':self.add(c*40)
        jobs=self.poll()
        self.assertEqual(len(jobs),5)
        self.assertEqual(len(list((self.share/'.bridge-space').glob('*.hold'))),0)
        self.assertEqual(self.app.db.execute('SELECT count(*) FROM thunder_offers').fetchone()[0],5)
        plans=[self.finish(job) for job in jobs[::-1]]
        self.assertTrue(self.t.dispatch(plans[-1],None)['wait'])
        for p in plans:
            self.assertTrue(self.t.dispatch(p,None)['native'])
            self.assertTrue(self.t.transfer_active())
            with self.assertRaises(ValueError):self.t.dispatch(dict(p,op='next'),None)
            with self.assertRaises(ValueError):self.t.dispatch(dict(p,op='chunk'),b'v')
            self.t.copy_local()
            self.assertTrue(self.t.row(p['h'])['ready'])
            self.assertEqual((self.t.folder(p['h'])/'clip.mp4').read_bytes(),self.data)
            self.assertTrue((self.share/p['h']/'clip.mp4').exists())
        self.poll()
        self.assertFalse((self.share/'.bridge-space').exists())

    def test_unrecorded_batch(self):
        p=self.finish(self.poll()[0])
        self.t.dispatch(p,None)
        self.t.local_sources(self.h,p['files'])
        part=self.t.folder(self.h)/'.part-0'
        size=len(self.data)//2
        part.write_bytes(self.data[:size])
        sig=self.t.signature(part)
        self.app.db.execute('INSERT INTO thunder_parts VALUES(?,?,?)',(self.h,0,sig))
        part.write_bytes(bytes([self.data[0]^1])+self.data[1:])
        self.t.copy_local()
        self.assertFalse(self.t.row(self.h)['ready'])
        self.assertEqual(self.app.db.execute('SELECT sig FROM thunder_parts').fetchone()[0],sig)
        part.write_bytes(self.data)
        self.app.db.execute("UPDATE thunder_jobs SET detail=''")
        self.t.copy_local()
        self.assertTrue(self.t.row(self.h)['ready'])

    def test_plan_recovery_before_receive_directory(self):
        p=self.finish(self.poll()[0])
        self.t.dispatch(p,None)
        folder=self.t.folder(self.h)
        (folder/'.ignore').unlink()
        folder.rmdir()
        self.t.copy_local()
        self.assertTrue(self.t.row(self.h)['ready'])
        self.assertEqual((folder/'clip.mp4').read_bytes(),self.data)
        self.assertFalse((folder/'.ignore').exists())

    def test_no_recreate_after_partial_lost(self):
        p=self.finish(self.poll()[0])
        self.t.dispatch(p,None)
        folder=self.t.folder(self.h)
        (folder/'.ignore').unlink()
        folder.rmdir()
        self.app.db.execute("INSERT INTO thunder_parts VALUES(?,0,'lost')",(self.h,))
        self.t.copy_local()
        self.assertFalse(folder.exists())
        self.assertFalse(self.t.row(self.h)['ready'])
        self.assertIn('错误',self.t.row(self.h)['detail'])

    def test_bt_media_only_transfer_keeps_permission_for_cleanup(self):
        import json
        job=self.finish(self.poll()[0])
        (self.share/self.h/'cover.jpg').write_bytes(b'cover')
        self.t.dispatch(dict(job,mediaOnly=True),None)
        self.t.copy_local()
        row=self.t.row(self.h)
        self.assertTrue(row['ready'])
        self.assertTrue(json.loads(row['files'])[0]['mediaOnly'])
        self.assertEqual((self.t.folder(self.h)/'clip.mp4').read_bytes(),self.data)
        self.assertFalse((self.t.folder(self.h)/'cover.jpg').exists())
        self.assertTrue((self.share/self.h/'clip.mp4').exists())

    def test_smb_plan_owns_transfer(self):
        p=self.finish(self.poll()[0])
        self.t.dispatch(p,None)
        self.assertEqual(self.poll(),[])
        self.t.dispatch(dict(p,op='error',reason='missing'),None)
        self.assertFalse(self.t.dispatch(dict(p,op='finish'),None)['turn'])
        self.assertEqual(self.t.transfer_head(),self.h)
        self.t.copy_local()
        self.assertTrue(self.t.row(self.h)['ready'])

    def test_short_clips_pinned_and_checked_once(self):
        folder=self.share/self.h
        folder.mkdir(exist_ok=True)
        files=[dict(name='TEST-123.mp4',size=8,companions=[
            dict(name='TEST-123-Food.mp4',size=2),dict(name='TEST-123-HD.mp4',size=3)])]
        for item in files+files[0]['companions']:(folder/item['name']).write_bytes(b'x'*item['size'])
        def probe(n):return '{"format":{"duration":%d},"streams":[{"duration":%d}]}'%(n,n)
        with patch('subprocess.check_output',side_effect=[probe(9500),probe(26),probe(61)]):
            with self.assertRaisesRegex(ValueError,'unverified'):self.t.local_sources(self.h,files)
        with patch('subprocess.check_output',side_effect=[probe(9500),probe(26),probe(39)]) as run:
            self.t.local_sources(self.h,files)
            self.t.local_sources(self.h,files)
            self.assertEqual(run.call_count,3)
            (folder/'TEST-123-HD.mp4').unlink()
            with self.assertRaises(ValueError):self.t.local_sources(self.h,files)

    def test_scheduler_slice(self):
        with patch.object(thunder,'BATCH',4096):
            p=self.finish(self.poll()[0])
            self.t.dispatch(p,None)
            self.app.wake.clear()
            self.t.copy_local(seconds=0)
            self.assertTrue(self.app.wake.is_set())
            self.assertFalse(self.t.writer.locked())
            self.assertTrue(self.t.transfer_active())
            self.assertEqual(self.t.transfer_head(),self.h)
            part=self.t.folder(self.h)/'.part-0'
            self.assertEqual(part.read_bytes(),self.data[:4096])
            self.assertEqual(self.t.verify_part(self.h,part,0),self.t.signature(part))
            self.assertFalse(self.t.publication_turn)
            self.t.copy_local(seconds=20)
            self.assertFalse(self.t.transfer_turn('next'))
            with self.t.library_write():pass
            self.t.publication_turn=False
            self.assertTrue(self.t.transfer_turn('next'))
            self.assertEqual((part.parent/'clip.mp4').read_bytes(),self.data)

    def test_interrupted_first_write(self):
        p=self.finish(self.poll()[0])
        self.t.dispatch(p,None)
        with patch.object(thunder,'BATCH',4096),patch('thunder.os.fsync',side_effect=InterruptedError):
            self.t.copy_local()
        part=self.t.folder(self.h)/'.part-0'
        sig=self.app.db.execute('SELECT sig FROM thunder_parts').fetchone()[0]
        self.assertEqual(int(sig.split(':')[2]),0)
        self.assertEqual(part.stat().st_size,4096)
        with part.open('r+b') as stream:stream.truncate(3000)
        self.app.db.execute("UPDATE thunder_jobs SET detail=''")
        self.t.copy_local()
        self.assertEqual((part.parent/'clip.mp4').read_bytes(),self.data)

    def test_resume(self):
        with patch.object(thunder,'BATCH',4096):
            p=self.finish(self.poll()[0])
            self.t.dispatch(p,None)
            original=self.t.receive
            def stop(*args,**kwargs):
                result=original(*args,**kwargs)
                if result.get('offset')==4096:raise InterruptedError
                return result
            with patch.object(self.t,'receive',stop):self.t.copy_local()
            self.assertEqual((self.t.folder(self.h)/'.part-0').stat().st_size,4096)
            self.t=thunder.Thunder(self.app,self.cfg)
            self.app.db.execute("UPDATE tasks SET error='interrupted'")
            self.t.retry(self.h)
            self.app.db.execute("UPDATE tasks SET error=''")
            self.t.copy_local()
            self.assertEqual((self.t.folder(self.h)/'clip.mp4').read_bytes(),self.data)

    def test_source_changed(self):
        p=self.finish(self.poll()[0])
        self.t.dispatch(p,None)
        self.t.local_sources(self.h,p['files'])
        src=self.share/self.h/'clip.mp4'
        src.unlink()
        src.write_bytes(b'x'*len(self.data))
        self.t.copy_local()
        self.assertIn('错误',self.t.row(self.h)['detail'])
        self.assertFalse(self.t.row(self.h)['ready'])

    def test_ambiguous_and_symlink(self):
        f=self.finish(self.poll()[0])
        folder=self.share/self.h
        (folder/'extra').mkdir()
        duplicate=folder/'extra'/'clip.mp4'
        duplicate.write_bytes(self.data)
        with self.assertRaises(ValueError):self.t.local_sources(self.h,f['files'])
        duplicate.unlink()
        duplicate.symlink_to(folder/'clip.mp4')
        with self.assertRaises(ValueError):self.t.local_sources(self.h,f['files'])
        duplicate.unlink()
        self.assertTrue(self.t.dispatch(f,None)['native'])
        with patch('thunder.shutil.disk_usage',return_value=SimpleNamespace(free=0,total=90*2**30)):
            self.t.copy_local()
        self.assertFalse(self.t.row(self.h)['ready'])

    def test_lost_ack_cannot_delete_new_source(self):
        p=self.finish(self.poll()[0])
        self.t.dispatch(p,None)
        self.t.copy_local()
        db=self.app.db
        db.execute("UPDATE tasks SET phase='cleanup'")
        db.execute("UPDATE thunder_source SET authorized=1")
        self.assertEqual(self.poll(),[])  # expired permit, files unchanged
        src=self.share/self.h/'clip.mp4'
        src.unlink()
        for restored in [False,True]:
            if restored:src.write_bytes(self.data)
            job,=self.poll()
            self.assertTrue(job['receiptOnly'])
            self.assertEqual(job['files'],[])
        db.execute("UPDATE tasks SET error='late ack'")
        self.t.retry(self.h)
        db.execute("UPDATE tasks SET error=''")
        job,=self.poll()
        self.assertTrue(job['receiptOnly'])
        self.t.dispatch(dict(job,op='cleaned',deleted=True),None)
        self.assertEqual(self.poll(),[])
        self.assertTrue(src.exists())

    def test_space_and_mount(self):
        with patch('thunder.shutil.disk_usage',return_value=SimpleNamespace(free=0,total=90*2**30)):
            self.assertEqual(self.poll(),[])
        self.share.rename(self.share.with_name('offline'))
        self.assertEqual(self.poll(),[])
        self.assertFalse(self.share.exists())

if __name__=='__main__':unittest.main()
