"""Isolated scheduler and receipt tests, using simulated time and generated identifiers."""
import sqlite3, tempfile, threading, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import bridge, thunder

class SlowQueue(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        (self.root/'thunder.key').write_text('0'*64)
        self.cfg=dict(MAX_DOWNLOADS='5',SLOW_REQUEUE='yes',SLOW_MINUTES='10',SLOW_KIB='200')
        db=self.db=sqlite3.connect(':memory:',isolation_level=None)
        self.addCleanup(db.close)
        db.row_factory=sqlite3.Row
        db.execute("CREATE TABLE tasks(h TEXT PRIMARY KEY,code TEXT,src TEXT,mode TEXT,phase TEXT,error TEXT)")
        db.execute("CREATE TABLE deferred(h TEXT PRIMARY KEY,due INTEGER)")
        self.clock=1000
        timer=patch.object(thunder.time,'monotonic',lambda:self.clock)
        timer.start()
        self.addCleanup(timer.stop)
        self.app=SimpleNamespace(db=db,state=self.root,ssd=self.root,wake=threading.Event(),
            note=lambda *a,**kw:None,check_after=1e20,next_probe=1e20,next_prune=1e20,
            running_h=None,progress={},step=lambda task:'waiting')
        self.t=self.app.thunder=thunder.Thunder(self.app,self.cfg)
        self.keys=[]
        self.ed='ed2k://|file|TEST-001.mp4|9000000000|'+'a'*32+'|/'
        for i in range(6):self.add(i<5)
        for h in self.keys[:5]:self.report(h,0)

    def add(self,active=False):
        i=len(self.keys)+1
        h=f'{i:040x}'
        self.keys.append(h)
        self.db.execute('INSERT INTO tasks VALUES(?,?,?,?,?,?)',(h,'TEST-%03d'%i,'LTX','new','waiting' if active else 'queued',''))
        self.t.assign(h,self.ed if i==1 else None)
        if active:self.db.execute('UPDATE thunder_jobs SET tid=? WHERE h=?',(str(i),h))
        return h

    def report(self,h,n,active=True):
        j=self.t.row(h)
        return self.t.dispatch(dict(op='progress',h=h,tid=j['tid'],nonce=j['nonce'],active=active,
            pct=1,received=n,total=9000000000),None).get('checkSlow',False)

    def permit(self,h):
        j=self.t.row(h)
        req=dict(h=h,tid=j['tid'],nonce=j['nonce'],received=self.t.samples[h]['last'])
        response=self.t.dispatch(dict(req,op='yieldPermit'),None)
        if response.get('permit'):return dict(req,op='yieldReceipt',permit=response['permit'],deleted=True)

    def run_for(self,h,seconds,rate=0):
        n=self.t.samples[h]['last']
        for i in range(seconds//10):
            self.clock+=10
            n+=rate*10
            if i<seconds//10-1:self.assertFalse(self.report(h,n))
            else:return self.report(h,n)

    def cycle(self):
        with patch.dict(bridge.env,self.cfg,clear=True):bridge.Bridge.cycle(self.app)

    def phase(self,h):return self.db.execute('SELECT phase FROM tasks WHERE h=?',(h,)).fetchone()[0]

    def test_tail_and_once(self):
        h=self.keys[0]
        self.assertTrue(self.run_for(h,600,199*1024))
        reply=self.permit(h)
        self.assertIsNotNone(reply)
        self.assertEqual(self.phase(h),'waiting')
        with self.assertRaises(ValueError):self.t.dispatch(dict(reply,permit='bad'),None)
        self.t=self.app.thunder=thunder.Thunder(self.app,self.cfg)
        jobs=self.t.dispatch(dict(op='poll',many=True,slowQueue=True),None)['jobs']
        self.assertEqual(jobs[0]['action'],'yieldReceipt')
        self.assertNotIn(h,[j['h'] for j in self.t.dispatch(dict(op='poll',many=True),None)['jobs']])
        self.t.dispatch(reply,None)
        self.assertEqual(self.phase(h),'queued')
        j=self.t.row(h)
        self.assertEqual((j['tid'],j['pct']),('',0))
        self.assertNotEqual(j['nonce'],reply['nonce'])
        self.assertEqual(tuple(self.db.execute('SELECT uri,received FROM thunder_source JOIN thunder_space USING(h) WHERE h=?',(h,)).fetchone()),(self.ed,0))
        self.assertTrue(self.t.dispatch(reply,None)['accepted'])
        with self.assertRaises(ValueError):self.t.dispatch(dict(reply,op='progress',pct=5),None)
        new=self.add()
        self.cycle()
        self.assertEqual(self.phase(self.keys[5]),'waiting')
        self.assertEqual(self.phase(h),'queued')
        self.db.execute("UPDATE tasks SET phase='done' WHERE h=?",(self.keys[5],))
        self.cycle()
        self.assertEqual((self.phase(h),self.phase(new)),('waiting','queued'))
        self.db.execute("UPDATE thunder_jobs SET tid='100' WHERE h=?",(h,))
        self.report(h,0)
        self.assertFalse(self.run_for(h,600))
        self.assertIsNone(self.permit(h))
        self.assertEqual(self.t.row(h)['tid'],'100')

    def test_breaks_and_threshold(self):
        h=self.keys[0]
        self.assertFalse(self.run_for(h,590))
        self.assertFalse(self.run_for(h,10,200*1024))
        self.assertFalse(self.run_for(h,590))
        self.clock+=30
        self.assertFalse(self.report(h,2048000))
        self.assertFalse(self.run_for(h,590))
        self.report(h,2048000,False)
        self.report(h,2048000)
        self.assertFalse(self.run_for(h,590))
        self.cfg['SLOW_KIB']='100'
        self.assertFalse(self.run_for(h,10))
        self.assertTrue(self.run_for(h,600))
        self.cfg['SLOW_REQUEUE']='no'
        self.assertIsNone(self.permit(h))

    def test_no_queue_or_spare_slots(self):
        h=self.keys[1]
        self.db.execute("UPDATE tasks SET phase='done' WHERE phase='queued'")
        self.assertFalse(self.run_for(h,600))
        self.add()
        self.cfg['MAX_DOWNLOADS']='6'
        self.report(h,0)
        self.assertFalse(self.run_for(h,600))
        self.cfg['MAX_DOWNLOADS']='5'
        self.report(h,0)
        self.assertTrue(self.run_for(h,600))
        self.db.execute("UPDATE thunder_space SET finished=1 WHERE h=?",(self.keys[0],))
        self.assertIsNone(self.permit(h))

    def test_50_downloads(self):
        while len(self.keys)<50:self.add()
        for i in range(60):
            self.clock+=10
            for h in self.keys[:5]:self.assertEqual(self.report(h,0),i==59)
        h=self.keys[0]
        reply=self.permit(h)
        for other in self.keys[1:5]:self.assertIsNone(self.permit(other))
        self.t.dispatch(reply,None)
        self.cycle()
        self.assertEqual([k for k in self.keys if self.phase(k)=='waiting'],self.keys[1:6])
        self.assertIsNone(self.permit(self.keys[1]))

    def test_rotate_all_fresh_backlog_without_loop(self):
        while len(self.keys)<50:self.add()
        def current():
            return [r[0] for r in self.db.execute("SELECT h FROM tasks WHERE phase='waiting'")]
        for turn in range(45):
            group=current()
            self.assertEqual(len(group),5)
            for h in group:self.report(h,0)
            for _ in range(60):
                self.clock+=10
                for h in group:ready=self.report(h,0)
            self.assertTrue(ready)
            h=group[0]
            self.t.dispatch(self.permit(h),None)
            self.cycle()
            self.assertEqual(current(),self.keys[turn+1:turn+6])
            self.db.execute("UPDATE thunder_jobs SET tid=? WHERE h=?",(str(100+turn),self.keys[turn+5]))
        # The only five still downloading have no fresh replacements.
        for h in current():
            self.report(h,0)
            self.assertFalse(self.run_for(h,600))
        self.assertEqual(self.db.execute("SELECT count(*) FROM thunder_yields WHERE state='moved'").fetchone()[0],45)
        self.db.execute("UPDATE tasks SET phase='done' WHERE phase='waiting'")
        self.cycle()
        self.assertEqual(current(),self.keys[:4])
        # The tail now contains 41 already-rotated jobs. A new arrival must
        # still start without discarding one byte from the four in flight.
        newcomer=self.add()
        self.cycle()
        self.assertEqual(current(),self.keys[:4]+[newcomer])
        self.assertEqual(self.db.execute('SELECT count(*) FROM thunder_yields').fetchone()[0],45)

    def rotated_queue(self):
        self.db.execute("INSERT INTO thunder_yields(h,state,tail) SELECT h,'moved',6 FROM tasks ORDER BY rowid")
        self.db.execute("UPDATE tasks SET phase='queued'")
        self.db.execute("UPDATE thunder_jobs SET tid='',detail='',pct=0")
        self.t.last=self.clock

    def test_new_slot_survives_restart_and_late_arrivals(self):
        self.rotated_queue()
        self.cycle()
        first=self.keys[:4]
        for i,h in enumerate(first):
            self.assertEqual(self.phase(h),'waiting')
            self.db.execute("UPDATE thunder_jobs SET tid=? WHERE h=?",(str(i+100),h))
            self.report(h,90000+i)
        def fingerprint():
            return [tuple(row) for row in self.db.execute("""SELECT t.h,j.tid,j.nonce,s.received
                FROM tasks t JOIN thunder_jobs j USING(h) JOIN thunder_space s USING(h)
                WHERE j.tid!='' ORDER BY t.rowid""")]
        before=fingerprint()
        self.t=self.app.thunder=thunder.Thunder(self.app,self.cfg)
        self.t.last=self.clock
        new=self.add()
        next_new=self.add()
        self.cycle()
        self.assertEqual(self.phase(self.keys[4]),'queued')
        self.assertEqual(self.phase(new),'waiting')
        self.assertEqual(self.phase(next_new),'queued')
        self.assertEqual(fingerprint(),before)
        self.db.execute("UPDATE thunder_jobs SET tid='1234' WHERE h=?",(new,))
        self.report(new,0)
        self.assertTrue(self.run_for(new,600))
        self.t.dispatch(self.permit(new),None)
        self.cycle()
        self.assertEqual(self.phase(next_new),'waiting')
        self.assertEqual(self.phase(new),'queued')
        self.assertEqual(fingerprint(),before)

    def test_reserve_bounds_and_existing_full_queue(self):
        self.rotated_queue()
        self.cfg['SLOW_NEW_SLOTS']='0'
        self.cycle()
        self.assertEqual([self.phase(h) for h in self.keys],['waiting']*5+['queued'])
        self.cfg['SLOW_NEW_SLOTS']='2'
        new=self.add()
        self.cycle()
        self.assertEqual([self.phase(h) for h in self.keys],['waiting']*5+['queued']*2)
        self.db.execute("UPDATE tasks SET phase='done' WHERE h=?",(self.keys[0],))
        self.cycle()
        self.assertEqual(self.phase(new),'waiting')
        self.assertEqual(self.phase(self.keys[5]),'queued')
        self.db.execute("UPDATE tasks SET phase='queued' WHERE h!=?",(new,))
        self.db.execute("UPDATE tasks SET phase='done' WHERE h=?",(new,))
        self.cycle()
        self.assertEqual([self.phase(h) for h in self.keys[:6]],['waiting']*3+['queued']*3)
        self.cfg.update(MAX_DOWNLOADS='1',SLOW_NEW_SLOTS='31')
        self.db.execute("UPDATE tasks SET phase='queued' WHERE h!=?",(new,))
        self.cycle()
        self.assertEqual([self.phase(h) for h in self.keys[:6]],['waiting']+['queued']*5)
        self.cfg.update(MAX_DOWNLOADS='5',SLOW_REQUEUE='no')
        self.cycle()
        self.assertEqual([self.phase(h) for h in self.keys[:6]],['waiting']*5+['queued'])

    def test_fresh_tasks_can_use_all_slots(self):
        self.db.execute("UPDATE tasks SET phase='queued'")
        self.db.execute("UPDATE thunder_jobs SET tid='',detail='',pct=0")
        self.cfg['SLOW_NEW_SLOTS']='3'
        self.cycle()
        self.assertEqual([self.phase(h) for h in self.keys],['waiting']*5+['queued'])

    def test_reconnection_mid_cycle_cannot_overbook_active_downloads(self):
        with patch.object(self.t,'online',side_effect=iter([False]+[True]*30)):
            self.cycle()
        self.assertEqual([self.phase(h) for h in self.keys],['waiting']*5+['queued'])

    def test_skipped_or_failed_admissions_do_not_consume_capacity(self):
        self.db.execute("UPDATE tasks SET phase='done' WHERE h=?",(self.keys[0],))
        rejected=self.add()
        successor=self.add()
        def step(task):
            if task['h']==self.keys[5]:return 'skipped'
            if task['h']==rejected:raise bridge.Stop('test rejection')
            return 'waiting'
        self.app.step=step
        self.cycle()
        self.assertEqual(self.phase(self.keys[5]),'skipped')
        self.assertEqual(self.db.execute('SELECT error FROM tasks WHERE h=?',(rejected,)).fetchone()[0],'test rejection')
        self.assertEqual(self.phase(successor),'waiting')

    def test_permit_invalid_after_queue_change_or_speed_recovery(self):
        h=self.keys[0]
        self.assertTrue(self.run_for(h,600))
        self.db.execute("UPDATE tasks SET error='stopped' WHERE phase='queued'")
        self.assertIsNone(self.permit(h))
        self.db.execute("UPDATE tasks SET error='' WHERE phase='queued'")
        self.clock+=1
        self.assertFalse(self.report(h,1048576))
        self.assertIsNone(self.permit(h))
        self.clock+=6
        self.assertIsNone(self.permit(h))
        self.assertFalse(self.db.execute('SELECT 1 FROM thunder_yields').fetchone())

    def test_space_and_counter_rechecked_before_authorization(self):
        h=self.keys[0]
        self.t.share=str(self.root)
        self.cfg['SSD_RESERVE_GIB']='20'
        required=20*2**30+4*9000000000+self.t.hold_size(8*2**30)
        with patch.object(self.t,'local_free',return_value=required-1) as free:
            self.assertFalse(self.run_for(h,600))
            free.return_value=required
            self.assertTrue(self.run_for(h,10))
            free.return_value=required-1
            self.assertIsNone(self.permit(h))
            free.side_effect=OSError()
            self.assertIsNone(self.permit(h))
        self.t.share=''
        self.report(h,12345678)
        self.report(h,0)
        self.assertFalse(self.run_for(h,600))
        self.assertIsNone(self.permit(h))
        self.assertFalse(self.db.execute("SELECT 1 FROM thunder_yields").fetchone())

    def test_confirmed_residue_frees_slot_and_rechecks_without_delete(self):
        h=self.keys[0]
        self.assertTrue(self.run_for(h,600))
        reply=self.permit(h)
        self.t.share=str(self.root)
        folder=self.root/h
        folder.mkdir()
        keep=folder/'unrelated.mp4'
        keep.write_bytes(b'keep')
        self.assertTrue(self.t.dispatch(reply,None)['accepted'])
        self.assertTrue(self.t.dispatch(reply,None)['accepted'])
        with self.assertRaises(ValueError):self.t.dispatch(dict(reply,deleted=False),None)
        self.assertEqual(keep.read_bytes(),b'keep')
        self.assertEqual(self.phase(h),'waiting')
        self.cycle()
        next_h=self.keys[5]
        self.assertEqual(self.phase(next_h),'waiting')
        self.db.execute("UPDATE thunder_jobs SET tid='6' WHERE h=?",(next_h,))
        self.report(next_h,0)
        self.add()
        self.cfg['THUNDER_SMB_ROOT']=str(self.root)
        self.t=self.app.thunder=thunder.Thunder(self.app,self.cfg)
        def poll():
            jobs=self.t.dispatch(dict(op='poll',many=True,slowQueue=True),None)['jobs']
            self.assertNotIn(h,[j['h'] for j in jobs])
            self.assertEqual(len(jobs),5)
        poll()
        self.assertEqual(keep.read_bytes(),b'keep')
        self.assertEqual(self.phase(h),'waiting')
        with patch.object(self.t,'local_free',return_value=100*2**30):
            self.assertTrue(self.t.can_yield(next_h,5,0))
        keep.unlink()
        self.clock+=29
        poll()
        self.assertEqual(self.phase(h),'waiting')
        self.clock+=1
        poll()
        self.assertEqual(self.phase(h),'queued')
        nonce=self.t.row(h)['nonce']
        self.assertTrue(self.t.dispatch(reply,None)['accepted'])
        self.assertEqual(nonce,self.t.row(h)['nonce'])

    def test_residue_does_not_follow_links_or_assume_share_available(self):
        h=self.keys[0]
        folder=self.root/h
        self.t.share=str(folder)
        self.assertFalse(self.t.cleared_folder(h))
        self.t.share=str(self.root)
        self.assertTrue(self.t.cleared_folder(h))
        folder.mkdir()
        (folder/'nested').mkdir()
        self.assertTrue(self.t.cleared_folder(h))
        (folder/'nested'/'link').symlink_to(self.root)
        self.assertFalse(self.t.cleared_folder(h))

    def test_upgrade_does_not_lose_an_outstanding_permit(self):
        self.assertTrue(self.run_for(self.keys[0],600))
        reply=self.permit(self.keys[0])
        self.db.execute("DROP INDEX thunder_yield_state")
        self.db.execute("ALTER TABLE thunder_yields DROP COLUMN confirmed")
        self.t=self.app.thunder=thunder.Thunder(self.app,self.cfg)
        jobs=self.t.dispatch(dict(op='poll',many=True,slowQueue=True),None)['jobs']
        self.assertEqual(jobs[0]['action'],'yieldReceipt')
        self.assertEqual(jobs[0]['permit'],reply['permit'])
        self.assertTrue(self.t.dispatch(reply,None)['accepted'])
        self.assertEqual(self.phase(self.keys[0]),'queued')

    def test_not_deleted(self):
        h=self.keys[1]
        self.assertTrue(self.run_for(h,600))
        reply=self.permit(h)
        self.t.dispatch(dict(reply,deleted=False),None)
        self.assertEqual(self.t.row(h)['tid'],reply['tid'])
        self.assertEqual(self.phase(h),'waiting')
        self.report(h,0)
        self.assertFalse(self.run_for(h,600))

if __name__=='__main__':unittest.main()
