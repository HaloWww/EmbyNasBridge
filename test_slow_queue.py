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
        self.cfg=dict(MAX_DOWNLOADS='5',AUTO_PAUSE='yes',SLOW_MINUTES='10',SLOW_KIB='200')
        db=self.db=sqlite3.connect(':memory:',isolation_level=None)
        self.addCleanup(db.close)
        db.row_factory=sqlite3.Row
        db.execute("CREATE TABLE tasks(h TEXT PRIMARY KEY,code TEXT,src TEXT,mode TEXT,phase TEXT,error TEXT)")
        db.execute("CREATE TABLE deferred(h TEXT PRIMARY KEY,due INTEGER)")
        self.clock=1000
        timer=patch.object(thunder.time,'monotonic',lambda:self.clock)
        timer.start()
        self.addCleanup(timer.stop)
        self.app=SimpleNamespace(reconcile_late_index=lambda:None,db=db,state=self.root,ssd=self.root,wake=threading.Event(),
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

    def cycle(self):
        with patch.dict(bridge.env,self.cfg,clear=True):bridge.Bridge.cycle(self.app)

    def phase(self,h):return self.db.execute('SELECT phase FROM tasks WHERE h=?',(h,)).fetchone()[0]

    def test_real_poll_to_cycle_to_poll_backfills_five_space_waiters(self):
        self.t.share=str(self.root/'Downloads')
        Path(self.t.share).mkdir()
        self.cfg.update(THUNDER_SMB_ROOT=self.t.share,SSD_RESERVE_GIB='0',AUTO_PAUSE='no')
        self.db.execute("UPDATE thunder_jobs SET tid='',pct=0,detail=''")
        self.db.execute("UPDATE thunder_space SET received=0,estimate=?",(10*2**30,))
        small=self.keys[-1]
        self.db.execute("UPDATE thunder_space SET estimate=4096 WHERE h=?",(small,))
        self.t.local_free=lambda:self.t.hold_size(4096)
        poll=lambda:self.t.dispatch(dict(op='poll',many=True,createV1=True),None)['jobs']
        self.assertEqual(poll(),[])
        self.cycle()
        self.assertEqual(self.t.slot_count(),5)
        self.assertEqual([j['h'] for j in poll()],[small])
        self.assertEqual(self.db.execute('SELECT h FROM thunder_offers').fetchone()[0],small)
        self.assertEqual(len([h for h in self.keys[:5] if self.phase(h)=='queued']),1)
        self.assertEqual(self.db.execute('SELECT count(*) FROM tasks').fetchone()[0],6)
        self.assertEqual(self.t.dispatch(dict(op='progress',h=small,nonce=self.t.row(small)['nonce'],tid='9',pct=1,received=10,total=4096),None).get('checkSlow',False),False)
        self.assertEqual(self.t.row(small)['tid'],'9')

    def test_slow_requeue_boundaries(self):
        self.cfg.update(SLOW_REQUEUE='yes',SLOW_MINUTES='3',AUTO_PAUSE='no')
        h=self.keys[0]
        j=self.t.row(h)
        msg=dict(protocol='requeue-v2',h=h,nonce=j['nonce'],tid=j['tid'],received=0)
        def progress():
            return self.t.dispatch(dict(msg,op='progress',active=True,pct=0,total=9000000000),None)
        def permit():
            return self.t.dispatch(dict(msg,op='yieldPermit'),None)
        self.db.execute('UPDATE thunder_space SET estimate=9000000000')
        self.assertFalse(progress())
        for i in range(17):
            self.clock+=10
            self.assertFalse(progress())
        self.clock+=10
        self.assertTrue(progress()['checkSlow'])
        self.cfg['SLOW_KIB']='100'
        self.assertFalse(permit())
        self.cfg['SLOW_KIB']='200'
        self.db.execute("UPDATE tasks SET phase='done' WHERE h=?",(self.keys[5],))
        self.assertFalse(permit())
        self.db.execute("UPDATE tasks SET phase='queued' WHERE h=?",(self.keys[5],))
        self.assertFalse(self.t.dispatch(dict(msg,op='yieldPermit',received=None),None))
        granted=permit()
        self.assertIn('permit',granted)
        receipt=dict(msg,op='yieldReceipt',deleted=True,permit=granted['permit'])
        self.assertTrue(self.t.dispatch(receipt,None)['accepted'])
        self.assertTrue(self.t.dispatch(receipt,None)['accepted'])
        self.assertEqual(self.phase(h),'queued')
        self.assertEqual(self.db.execute('SELECT uri FROM thunder_source WHERE h=?',(h,)).fetchone()[0],self.ed)
        self.cycle()
        self.assertEqual(self.phase(self.keys[5]),'waiting')
        self.assertEqual(self.phase(h),'queued')
        self.assertFalse(self.t.can_yield(h,5,0))

    def test_zero_report_after_positive_or_missing_counters_never_permits_deletion(self):
        self.cfg.update(SLOW_REQUEUE='yes',SLOW_MINUTES='1')
        self.db.execute('UPDATE thunder_space SET estimate=9000000000')
        h=self.keys[0];j=self.t.row(h)
        m=dict(protocol='requeue-v2',h=h,nonce=j['nonce'],tid=j['tid'],total=9000000000)
        self.t.dispatch(dict(m,op='progress',received=1,pct=0,active=True),None)
        self.assertFalse(self.t.can_yield(h,5,0))
        for _ in range(20):
            self.clock+=10
            self.assertFalse(self.t.dispatch(dict(m,op='progress',received=0,pct=0,active=True),None))
        self.assertEqual(self.db.execute('SELECT received FROM thunder_space WHERE h=?',(h,)).fetchone()[0],1)
        for n in (None,-1,False,0,1):
            self.assertFalse(self.t.dispatch(dict(m,op='yieldPermit',received=n),None))
        self.assertEqual(self.phase(h),'waiting')
        self.assertFalse(self.db.execute("SELECT 1 FROM thunder_yields WHERE state='issued'").fetchone())

    def test_positive_permit_read_and_protected_receipt_persist_high_water(self):
        self.cfg.update(SLOW_REQUEUE='yes',SLOW_MINUTES='1')
        self.db.execute('UPDATE thunder_space SET estimate=9000000000')
        def request(h):
            j=self.t.row(h)
            return dict(protocol='requeue-v2',h=h,nonce=j['nonce'],tid=j['tid'],total=9000000000,received=0)
        x,y=(request(h) for h in self.keys[:2])
        for _ in range(19):
            self.clock+=10
            for p in (x,y):self.t.dispatch(dict(p,op='progress',active=True,pct=0),None)
        self.assertFalse(self.t.dispatch(dict(x,op='yieldPermit',received=1),None))
        self.assertFalse(self.t.can_yield(x['h'],5,0))
        self.assertEqual(self.db.execute('SELECT received FROM thunder_space WHERE h=?',(x['h'],)).fetchone()[0],1)
        permit=self.t.dispatch(dict(y,op='yieldPermit'),None)
        self.assertEqual(permit['maxReceived'],0)
        reply=dict(y,op='yieldReceipt',permit=permit['permit'],deleted=False,protectedProgress=True,protectedReceived=17)
        self.assertTrue(self.t.dispatch(reply,None)['accepted'])
        self.t=self.app.thunder=thunder.Thunder(self.app,self.cfg)
        self.assertFalse(self.t.can_yield(y['h'],5,0))
        self.assertEqual(self.db.execute('SELECT received FROM thunder_space WHERE h=?',(y['h'],)).fetchone()[0],17)

    def test_retry_history_only_counts_confirmed_deletions(self):
        self.db.execute('CREATE TABLE events(h TEXT,detail TEXT)')
        self.db.execute('ALTER TABLE thunder_yields DROP COLUMN moves')
        h=self.keys[0]
        self.db.execute("INSERT INTO thunder_yields(h,state) VALUES(?,'moved')",(h,))
        for detail in ['低速已让位，排队等待重新下载']*3+['持续低速，迅雷已清理临时文件，保留链接']*2:
            self.db.execute('INSERT INTO events VALUES(?,?)',(h,detail))
        self.t=self.app.thunder=thunder.Thunder(self.app,self.cfg)
        moves=lambda:self.db.execute('SELECT moves FROM thunder_yields WHERE h=?',(h,)).fetchone()[0]
        self.assertEqual(moves(),2)
        self.db.execute("DELETE FROM events")
        self.t=self.app.thunder=thunder.Thunder(self.app,self.cfg)
        self.assertEqual(moves(),2)
        self.cfg.update(SLOW_REQUEUE='yes',SLOW_MINUTES='3')
        self.db.execute('UPDATE thunder_space SET estimate=9000000000')
        j=self.t.row(h)
        m=dict(h=h,nonce=j['nonce'],tid=j['tid'],protocol='requeue-v2',received=0,total=9000000000)
        for _ in range(19):
            self.clock+=10
            answer=self.t.dispatch(dict(m,op='progress',active=True,pct=0),None)
        self.assertTrue(answer['checkSlow'])
        grant=self.t.dispatch(dict(m,op='yieldPermit'),None)
        self.assertEqual(grant['maxReceived'],0)
        reply=dict(m,op='yieldReceipt',permit=grant['permit'],deleted=True)
        notes=[]
        self.app.note=lambda task,detail,**kw:notes.append(detail)
        for _ in range(2):self.assertTrue(self.t.dispatch(reply,None)['accepted'])
        self.assertEqual(moves(),3)
        self.assertEqual(len(notes),1)
        self.assertIn('第 3 次让位，清理前最后上报 0 字节',notes[0])

    def test_progress_guard_and_stalled_release(self):
        self.cfg.update(SLOW_REQUEUE='yes',SLOW_MINUTES='3',AUTO_PAUSE='no')
        h=self.keys[0]
        self.db.execute("INSERT INTO thunder_yields(h,state,moves) VALUES(?,'moved',2)",(h,))
        self.db.execute('UPDATE thunder_space SET estimate=9000000000')
        policy=self.t.slow_policy()
        self.assertEqual([self.t.slow_wait(policy,1,None,n) for n in range(6)],[180,180,360,720,1440,1440])
        self.assertEqual(self.t.slow_wait(policy,0,9000000000,5),180)
        self.assertEqual(self.t.slow_wait(policy,95,100,5),1800)
        j=self.t.row(h)
        m=dict(h=h,nonce=j['nonce'],tid=j['tid'],protocol='requeue-v2',received=32*2**20,total=9000000000)
        def progress(advance):
            self.clock+=10
            m['received']+=advance
            return self.t.dispatch(dict(m,op='progress',active=True,pct=1),None)
        for _ in range(49):self.assertFalse(progress(100000))
        self.assertTrue(self.t.samples[h]['guarding'])
        self.assertFalse(self.t.dispatch(dict(m,op='yieldPermit'),None))
        for _ in range(9):self.assertFalse(progress(0))
        self.assertFalse(self.t.samples[h]['guarding'])
        for _ in range(35):self.assertFalse(progress(0))
        self.assertFalse(progress(0))
        self.assertFalse(self.t.dispatch(dict(m,op='yieldPermit'),None))
        self.assertEqual(self.phase(h),'waiting')

    def test_repeat_protection_does_not_lock_all_slots(self):
        self.cfg.update(SLOW_REQUEUE='yes',SLOW_MINUTES='3')
        self.db.execute("INSERT INTO thunder_yields(h,state,moves) SELECT h,'moved',2 FROM tasks")
        for n in range(14):
            self.clock+=10
            for i,h in enumerate(self.keys[:5]):
                self.report(h,(i+1)*64*2**20+n*100000)
                self.assertLessEqual(sum(s['guarding'] for s in self.t.samples.values()),4)
            if n==6:
                # Even the first complete window leaves one lane unprotected.
                displaced=self.t.samples[self.keys[0]]
                self.assertFalse(displaced['guarding'])
                self.assertEqual(displaced['start'],self.clock)
        self.assertEqual([self.t.samples[h]['guarding'] for h in self.keys[:5]],[False,True,True,True,True])

    def test_steady_slow_large_retries_are_protected_then_released_on_stall(self):
        self.cfg.update(SLOW_REQUEUE='yes',SLOW_MINUTES='3')
        self.db.execute('UPDATE thunder_space SET estimate=9000000000')
        requests=[]
        for h,moves,rate in zip(self.keys,(3,4),(8192,16384)):
            self.db.execute("INSERT INTO thunder_yields(h,state,moves) VALUES(?,'moved',?)",(h,moves))
            row=self.t.row(h)
            requests.append((dict(h=h,nonce=row['nonce'],tid=row['tid'],protocol='requeue-v2',
                                  total=9000000000),rate))
        # Neither download reaches 32 MiB within the old 12/24-minute grace.
        for sec in range(0,1501,10):
            self.clock+=10
            for msg,rate in requests:
                msg['received']=sec*rate
                self.assertFalse(self.t.dispatch(dict(msg,op='progress',active=True,pct=0),None))
                if sec>=120:self.assertTrue(self.t.samples[msg['h']]['guarding'])
        for msg,_ in requests:self.assertFalse(self.t.dispatch(dict(msg,op='yieldPermit'),None))
        msg=requests[0][0]
        for sec in range(10,811,10):
            self.clock+=10
            result=self.t.dispatch(dict(msg,op='progress',active=True,pct=0),None)
            self.assertFalse(result)  # Positive bytes stay protected after any stall.
        self.assertFalse(self.t.dispatch(dict(msg,op='yieldPermit'),None))
        self.assertEqual(self.phase(msg['h']),'waiting')

    def test_reduced_floor_uses_live_threshold_at_permit_and_delete(self):
        self.cfg.update(SLOW_REQUEUE='yes',SLOW_MINUTES='1',SLOW_KIB='10')
        self.db.execute("INSERT INTO thunder_yields(h,state,moves) SELECT h,'moved',3 FROM tasks")
        self.db.execute('UPDATE thunder_space SET estimate=9000000000')
        floor=1024*120
        self.assertEqual(self.t.guard_floor(1000001,self.t.slow_policy(),3),10001)
        requests=[dict(h=h,nonce=self.t.row(h)['nonce'],tid=self.t.row(h)['tid'],protocol='requeue-v2',
                       total=9000000000) for h in self.keys[:2]]
        for sec in range(0,241,10):
            self.clock+=10
            for msg in requests:
                msg['received']=max(1,floor-1-(240-sec)*1024)
                result=self.t.dispatch(dict(msg,op='progress',active=True,pct=0),None)
                self.assertFalse(result)
        self.assertFalse(self.t.dispatch(dict(requests[0],op='yieldPermit',received=floor),None))
        self.assertFalse(self.t.dispatch(dict(requests[1],op='yieldPermit'),None))

    def test_fast_retries_free_guards_only_after_sustained_recovery(self):
        self.cfg.update(SLOW_REQUEUE='yes',SLOW_MINUTES='3')
        self.db.execute("INSERT INTO thunder_yields(h,state,moves) SELECT h,'moved',3 FROM tasks")
        keys=self.keys[:5]
        counts=[(i+1)*64*2**20 for i in range(5)]
        def minute(speed):
            for _ in range(6):
                self.clock+=10
                for i,h in enumerate(keys):
                    counts[i]+=(speed if i else 16)*1024*10
                    self.report(h,counts[i])
                    self.assertLessEqual(sum(s['guarding'] for s in self.t.samples.values()),4)
            return [self.t.samples[h]['guarding'] for h in keys]
        for i,h in enumerate(keys):self.report(h,counts[i])
        original=[False,True,True,True,True]
        self.assertEqual(minute(16),original)
        self.assertEqual(minute(300),original)
        self.assertEqual(minute(16),original)
        self.assertEqual(minute(200),original)
        self.assertEqual(minute(200),[True,False,False,False,False])
        self.assertEqual(minute(0),[True,False,False,False,False])
        self.assertEqual(minute(16),original)

    def test_confirmed_move_logs_last_permit_bytes_once_after_restart(self):
        self.cfg.update(SLOW_REQUEUE='yes',SLOW_MINUTES='3')
        self.db.execute('UPDATE thunder_space SET estimate=9000000000')
        h=self.keys[0]
        self.db.execute("INSERT INTO thunder_yields(h,state,moves,permit_received) VALUES(?,'moved',1,500)",(h,))
        msg=dict(h=h,nonce=self.t.row(h)['nonce'],tid='1',protocol='requeue-v2',total=9000000000)
        notes=[]
        self.app.note=lambda task,detail,**kw:notes.append(detail)
        for _ in range(19):
            self.clock+=10
            result=self.t.dispatch(dict(msg,op='progress',received=700,active=True,pct=0),None)
        self.assertFalse(result)
        self.assertFalse(self.t.dispatch(dict(msg,op='yieldPermit',received=800),None))
        # An already-issued legacy permit might have been completed before
        # the upgrade. Record its actual historical receipt once, never
        # create a new permit for this positive-byte download.
        permit='a'*32
        self.db.execute("UPDATE thunder_yields SET state='issued',nonce=?,tid=?,permit=?,permit_received=800 WHERE h=?",
                        (msg['nonce'],msg['tid'],permit,h))
        self.assertFalse(notes)
        self.t=self.app.thunder=thunder.Thunder(self.app,self.cfg)
        reply=dict(msg,op='yieldReceipt',permit=permit,deleted=True)
        for _ in range(2):self.assertTrue(self.t.dispatch(reply,None)['accepted'])
        self.assertEqual(len(notes),1)
        self.assertIn('第 2 次让位，清理前最后上报 800 字节',notes[0])
        self.assertEqual(self.db.execute('SELECT received FROM thunder_space WHERE h=?',(h,)).fetchone()[0],0)

    def test_progress_floor_rechecked_before_permit_and_delete(self):
        self.cfg.update(SLOW_REQUEUE='yes',SLOW_MINUTES='3',AUTO_PAUSE='no')
        self.db.execute("INSERT INTO thunder_yields(h,state,moves) SELECT h,'moved',2 FROM tasks")
        self.db.execute('UPDATE thunder_space SET estimate=9000000000')
        requests=[]
        # Both the 32 MiB limit and the first whole byte reaching 1%.
        for h,total,threshold in zip(self.keys,(9000000000,1000000001),(32*2**20,10000001)):
            j=self.t.row(h)
            requests.append((dict(h=h,nonce=j['nonce'],tid=j['tid'],protocol='requeue-v2',total=total),threshold))
        for i in range(37):
            self.clock+=10
            for msg,threshold in requests:
                msg['received']=threshold-1-(36-i)*100000
                res=self.t.dispatch(dict(msg,op='progress',active=True,pct=0),None)
                self.assertFalse(res)
        for msg,threshold in requests:
            self.assertFalse(self.t.dispatch(dict(msg,op='yieldPermit',received=threshold),None))
            self.assertFalse(self.t.dispatch(dict(msg,op='yieldPermit'),None))

    def test_near_tied_retries_leave_a_real_yield_opportunity(self):
        self.cfg.update(SLOW_REQUEUE='yes',SLOW_MINUTES='3',AUTO_PAUSE='no')
        self.db.execute("INSERT INTO thunder_yields(h,state,moves) SELECT h,'moved',2 FROM tasks")
        self.db.execute('UPDATE thunder_space SET estimate=9000000000')
        # Every incoming report temporarily exceeds all the stale values.
        # Without a shared snapshot each task is protected when it reports.
        for n in range(43):
            self.clock+=10
            for i,h in enumerate(self.keys[:5]):
                received=64*2**20+n*100000+i
                msg=dict(h=h,nonce=self.t.row(h)['nonce'],tid=str(i+1),protocol='requeue-v2',
                         received=received,total=9000000000)
                res=self.t.dispatch(dict(msg,op='progress',active=True,pct=1),None)
                self.assertFalse(res)
                if n==42:self.assertFalse(self.t.dispatch(dict(msg,op='yieldPermit'),None))
        self.assertEqual(self.t.slot_count(),5)

    def test_guarded_receipt_can_retry_but_not_replay(self):
        self.cfg.update(SLOW_REQUEUE='yes',SLOW_MINUTES='3')
        self.db.execute('UPDATE thunder_space SET estimate=9000000000')
        h=self.keys[0]
        reply=dict(self.legacy(h),deleted=False,protectedProgress=True)
        for _ in range(2):self.assertTrue(self.t.dispatch(reply,None)['accepted'])
        self.assertTrue(self.t.can_yield(h,5,0))
        self.assertEqual(self.phase(h),'waiting')

    def test_protection_at_byte_boundary_and_live_change(self):
        self.cfg.update(SLOW_REQUEUE='yes',SLOW_MINUTES='3')
        self.db.execute('UPDATE thunder_space SET estimate=9000000000')
        h=self.keys[0]
        j=self.t.row(h)
        msg=dict(protocol='requeue-v2',h=h,nonce=j['nonce'],tid=j['tid'],received=8100000000,total=9000000000)
        def tick():
            self.clock+=10
            return self.t.dispatch(dict(msg,op='progress',active=True,pct=90),None)
        for i in range(18):self.assertFalse(tick())
        self.assertFalse(tick())
        msg['received']+=1
        self.assertFalse(self.t.dispatch(dict(msg,op='yieldPermit'),None))
        for i in range(162):self.assertFalse(tick())
        self.cfg.update(HIGH_PROGRESS_MINUTES='4',HIGH_PROGRESS_PCT='85')
        self.assertFalse(self.t.dispatch(dict(msg,op='yieldPermit'),None))
        for i in range(25):self.assertFalse(tick())
        self.assertFalse(self.t.dispatch(dict(msg,op='yieldPermit'),None))
        self.cfg.update(SLOW_MINUTES='15')
        self.assertEqual(self.t.slow_wait(self.t.slow_policy(),99,100),900)

    def test_repeat_moves_use_new_claim_and_fifo_after_fresh(self):
        self.cfg.update(SLOW_REQUEUE='yes',SLOW_MINUTES='3',AUTO_PAUSE='no')
        h,other=self.keys[0],self.keys[5]
        self.db.execute("INSERT INTO thunder_yields(h,state,tail) SELECT h,'moved',6 FROM tasks")
        stale=None
        for i in range(2):
            self.db.execute('UPDATE thunder_space SET estimate=9000000000')
            j=self.t.row(h)
            msg=dict(protocol='requeue-v2',h=h,nonce=j['nonce'],tid=j['tid'],received=0)
            for step in range(i,19):
                self.clock+=10
                result=self.t.dispatch(dict(msg,op='progress',active=True,pct=0,total=9000000000),None)
                self.assertEqual(bool(result),step==18)
            granted=self.t.dispatch(dict(msg,op='yieldPermit'),None)
            receipt=dict(msg,op='yieldReceipt',deleted=True,permit=granted['permit'])
            if stale:
                with self.assertRaises((ValueError,RuntimeError)):self.t.dispatch(stale,None)
            self.assertTrue(self.t.dispatch(receipt,None)['accepted'])
            self.assertNotEqual(self.t.row(h)['nonce'],j['nonce'])
            self.assertEqual(self.db.execute('SELECT uri FROM thunder_source WHERE h=?',(h,)).fetchone()[0],self.ed)
            stale=receipt
            if i==0:
                fresh=self.add()
                self.cycle()
                self.assertEqual(self.phase(fresh),'waiting')
                self.assertEqual(self.phase(other),'queued')
                self.db.execute("UPDATE tasks SET phase='done' WHERE h=?",(fresh,))
            self.cycle()
            self.assertEqual(self.phase(other),'waiting')
            self.assertEqual(self.phase(h),'queued')
            self.db.execute("UPDATE tasks SET phase='done' WHERE h=?",(other,))
            self.cycle()
            self.db.execute("UPDATE thunder_jobs SET tid=? WHERE h=?",(str(90+i),h))
            self.report(h,0)
            self.assertFalse(self.t.can_yield(h,5,0))
            other=self.add()
            self.db.execute("INSERT INTO thunder_yields(h,state,tail) VALUES(?,'moved',9)",(other,))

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


    def legacy(self,h):
        row=self.t.row(h)
        self.db.execute("""INSERT INTO thunder_yields(h,nonce,tid,permit,state,stamp)
             VALUES(?,?,?,'legacy','issued',0)""",(h,row['nonce'],row['tid']))
        return dict(h=h,nonce=row['nonce'],tid=row['tid'],op='yieldReceipt',permit='legacy',deleted=True)

    def run_for(self,h,seconds):
        for _ in range(seconds//10):
            self.clock+=10
            self.assertFalse(self.report(h,0))

    def measure(self):
        self.clock+=10
        for h,n in zip(self.keys,[400000,80000,9000,445000,40000]):self.report(h,n)

    def ctrl(self,cmd=None,result=None):
        return self.t.dispatch(dict(cmd or {},op='control',result=result),None)

    def test_all_old_use_every_slot_and_legacy_cannot_delete(self):
        self.db.execute("INSERT INTO thunder_yields(h,state,tail) SELECT h,'moved',6 FROM tasks")
        self.db.execute("UPDATE tasks SET phase='queued'")
        self.cfg.update(SLOW_NEW_SLOTS='1',SLOW_REQUEUE='yes')
        self.cycle()
        self.assertEqual(self.t.slot_count(),5)
        self.measure()
        self.assertFalse(self.ctrl())
        h=self.keys[0]
        self.report(h,0)
        self.run_for(h,660)
        self.assertEqual(self.t.dispatch(dict(op='yieldPermit',h=h,nonce=self.t.row(h)['nonce'],tid='1',received=0),None),{})
        self.assertEqual(self.t.row(h)['tid'],'1')

    def test_new_preempts_slowest_then_resumes_same_claim(self):
        self.db.execute("INSERT INTO thunder_yields(h,state,tail) SELECT h,'moved',6 FROM tasks")
        while len(self.keys)<50:
            self.db.execute("INSERT INTO thunder_yields(h,state,tail) VALUES(?,'moved',6)",(self.add(),))
        newcomer=self.add()
        self.measure()
        cmd=self.ctrl()
        h=self.keys[2]
        self.assertEqual((cmd['h'],cmd['action']),(h,'pause'))
        self.assertTrue(self.ctrl(cmd,'check')['proceed'])
        self.assertEqual(self.ctrl()['action'],'verify')
        self.assertEqual(self.t.slot_count(),5)
        self.assertFalse(self.ctrl(dict(cmd,token='bad'),'paused'))
        self.assertTrue(self.ctrl(cmd,'paused'))
        self.assertFalse(self.ctrl(cmd,'paused'))
        self.assertEqual(self.t.slot_count(),4)
        self.cycle()
        self.assertEqual(self.phase(newcomer),'waiting')
        self.assertEqual(self.phase(self.keys[5]),'queued')
        self.assertEqual(self.t.slot_count(),5)
        self.assertFalse(self.ctrl())
        self.t=self.app.thunder=thunder.Thunder(self.app,self.cfg)
        self.t.last=self.clock
        self.cycle()
        self.assertEqual(self.t.slot_count(),5)
        self.db.execute('UPDATE thunder_space SET finished=1 WHERE h=?',(newcomer,))
        self.cycle()
        resume=self.ctrl()
        self.assertEqual((resume['action'],resume['tid'],resume['nonce']),('resume',cmd['tid'],cmd['nonce']))
        self.assertTrue(self.ctrl(resume,'running'))
        self.assertFalse(self.ctrl(resume,'running'))
        self.assertEqual(self.db.execute("select received from thunder_space where h=?",(h,)).fetchone()[0],9000)
        self.assertEqual(self.t.slot_count(),5)
        self.assertEqual(self.phase(self.keys[5]),'queued')

    def test_manual_pause_wait_and_resume(self):
        h=self.keys[0]
        row=self.t.row(h)
        p=dict(op='progress',h=h,nonce=row['nonce'],tid=row['tid'],pct=1,received=50,active=False)
        self.t.dispatch(p,None)
        self.assertEqual(self.t.slot_count(),5)
        self.t.dispatch(dict(p,paused=True),None)
        self.assertEqual(self.t.slot_count(),4)
        self.cycle()
        self.assertEqual(self.phase(self.keys[5]),'waiting')
        self.assertFalse(self.ctrl())
        self.t.dispatch(dict(p,paused=False,active=True),None)
        self.assertFalse(self.db.execute('SELECT 1 FROM thunder_pauses').fetchone())

    def test_yield_cannot_spend_a_paused_download_reservation(self):
        self.cfg.update(SLOW_REQUEUE='yes',AUTO_PAUSE='no',SSD_RESERVE_GIB='0')
        paused=self.add(True)
        self.report(paused,0)
        self.db.execute("INSERT INTO thunder_pauses(h,nonce,tid,state,stamp) SELECT h,nonce,tid,'manual',1 FROM thunder_jobs WHERE h=?",(paused,))
        self.t.share=str(self.root)
        cost=self.t.hold_size(8*2**30)
        with patch.object(self.t,'local_free',return_value=cost) as free,patch.object(
            self.t,'outstanding',side_effect=lambda key,size,n:size if key==paused else 0):
            self.assertFalse(self.t.can_yield(self.keys[0],5,0))
            free.return_value+=9000000000
            self.assertTrue(self.t.can_yield(self.keys[0],5,0))

    def test_disk_budget_keeps_paused_bytes_reserved(self):
        self.measure()
        self.t.share=str(self.root)
        needed=20*2**30+5*9000000000-sum([400000,80000,9000,445000,40000])+self.t.hold_size(8*2**30)
        with patch.object(self.t,'local_free',return_value=needed-1) as free:
            self.assertFalse(self.ctrl())
            free.side_effect=OSError()
            self.assertFalse(self.ctrl())
            free.side_effect=None
            free.return_value=needed
            self.assertEqual(self.ctrl()['action'],'pause')

    def test_offline_counter_rewind_and_missing_samples(self):
        self.assertFalse(self.ctrl())
        self.measure()
        self.report(self.keys[2],1)
        self.assertFalse(self.ctrl())
        self.clock+=30
        self.assertFalse(self.ctrl())
        self.assertFalse(self.t.online())

    def test_refusal_and_stale_receipt(self):
        self.measure()
        cmd=self.ctrl()
        self.assertTrue(self.ctrl(cmd,'refused'))
        self.assertFalse(self.ctrl(cmd,'paused'))
        self.assertFalse(self.ctrl())
        self.assertEqual(self.t.slot_count(),5)

    def test_early_finish_cancels_action(self):
        self.measure()
        cmd=self.ctrl()
        self.t.dispatch(dict(cmd,op='finish'),None)
        self.assertFalse(self.ctrl(cmd,'paused'))
        self.assertEqual(self.t.slot_count(),4)
        self.assertFalse(self.db.execute('SELECT 1 FROM thunder_pauses').fetchone())

    def test_recheck_stops_if_new_job_no_longer_waits(self):
        self.measure()
        cmd=self.ctrl()
        self.db.execute("UPDATE tasks SET phase='cancelled' WHERE h=?",(self.keys[5],))
        self.assertFalse(self.ctrl(cmd,'check')['proceed'])
        self.assertTrue(self.ctrl(cmd,'refused'))
        self.assertEqual(self.t.slot_count(),5)

    def test_recheck_stops_if_slowest_recovers(self):
        self.measure()
        cmd=self.ctrl()
        self.clock+=10
        self.report(cmd['h'],18000000)
        self.assertFalse(self.ctrl(cmd,'check')['proceed'])
        self.assertTrue(self.ctrl(cmd,'refused'))
        self.assertEqual(self.t.slot_count(),5)

    def test_manual_lend_preserves_claim_when_auto_off(self):
        self.cfg.update(AUTO_PAUSE='no')
        self.measure()
        self.assertFalse(self.ctrl())
        h=self.keys[1]
        with self.assertRaises(bridge.Stop):self.t.manual_yield(h,'wrong',bridge.Stop)
        self.assertTrue(self.t.manual_yield(h,'2',bridge.Stop)['requested'])
        cmd=self.ctrl()
        self.assertEqual(cmd['h'],h)
        with self.assertRaises(bridge.Stop):self.t.manual_yield(h,'2',bridge.Stop)
        self.assertTrue(self.ctrl(cmd,'check')['proceed'])
        self.assertTrue(self.ctrl(cmd,'paused'))
        self.cycle()
        self.assertEqual(self.phase(self.keys[5]),'waiting')
        self.db.execute('UPDATE thunder_space SET finished=1 WHERE h=?',(self.keys[5],))
        self.cycle()
        resume=self.ctrl()
        self.assertEqual((resume['action'],resume['token']),('resume',cmd['token']))
        self.assertTrue(self.ctrl(resume,'running'))
        self.assertEqual(self.t.row(h)['tid'],'2')

    def test_native_wait_does_not_block_slow_lane(self):
        self.measure()
        h=self.keys[0]
        self.t.samples.pop(h)
        self.assertFalse(self.ctrl())
        self.db.execute("""INSERT INTO thunder_failure_observations(h,nonce,tid,scope,status,received,observed)
            SELECT h,nonce,tid,'active','wait',0,unixepoch() FROM thunder_jobs WHERE h=?""",(h,))
        cmd=self.ctrl()
        self.assertEqual(cmd['h'],self.keys[2])
        self.db.execute("UPDATE thunder_pauses SET stamp=1")
        self.assertFalse(self.ctrl())
        self.assertNotEqual(self.ctrl()['h'],cmd['h'])

    def test_two_lent_slots_have_independent_receipts(self):
        self.add()
        def multi(cmd=None,result=None):
            return self.t.dispatch(dict(cmd or {},op='control',multiPause=True,result=result),None)
        self.measure()
        first=multi()
        self.assertTrue(multi(first,'check')['proceed'])
        multi(first,'paused')
        self.cycle()
        self.db.execute("UPDATE thunder_jobs SET tid='6' WHERE h=?",(self.keys[5],))
        for i in range(62):
            self.clock+=10
            for h,n in zip(self.keys[:6],[400000,80000,9000,445000,40000,900000]):
                if h!=first['h']:self.report(h,n)
        second=multi()
        self.assertNotEqual(second['h'],first['h'])
        self.assertTrue(multi(second,'check')['proceed'])
        multi(second,'paused')
        self.cycle()
        self.assertEqual(self.phase(self.keys[6]),'waiting')
        for h,old in zip(self.keys[5:7],[first,second]):
            self.db.execute("UPDATE thunder_space SET finished=1 WHERE h=?",(h,))
            self.cycle()
            cmd=multi()
            self.assertEqual((cmd['action'],cmd['token']),('resume',old['token']))
            self.assertTrue(multi(cmd,'running'))

    def test_multi_arrival_no_double_pause(self):
        for _ in range(20):self.add()
        self.measure()
        cmd=self.ctrl()
        self.assertTrue(self.ctrl(cmd,'check')['proceed'])
        self.ctrl(cmd,'paused')
        self.cycle()
        self.assertFalse(self.ctrl())
        self.assertEqual(self.t.slot_count(),5)
        self.assertEqual(self.phase(self.keys[5]),'waiting')
        self.assertEqual(self.phase(self.keys[6]),'queued')
        self.db.execute("UPDATE tasks SET error='failed' WHERE h=?",(self.keys[5],))
        self.cycle()
        self.assertEqual(self.ctrl()['action'],'resume')
        self.assertEqual(self.phase(self.keys[6]),'queued')

    def test_skip_during_admission_reserves_original_before_next_queued(self):
        next_job=self.add()
        self.measure()
        cmd=self.ctrl()
        self.assertTrue(self.ctrl(cmd,'check')['proceed'])
        self.ctrl(cmd,'paused')
        self.app.step=lambda task:'skipped' if task['h']==self.keys[5] else 'waiting'
        self.cycle()
        self.assertEqual(self.phase(self.keys[5]),'skipped')
        self.assertEqual(self.phase(next_job),'queued')
        self.assertEqual(self.ctrl()['action'],'resume')
        self.assertEqual(self.t.slot_count(),5)

    def test_agent_ack_when_button_repaints_late(self):
        self.measure()
        cmd=self.ctrl()
        self.assertFalse(self.ctrl(cmd,'paused'))
        self.assertTrue(self.ctrl(cmd,'check')['proceed'])
        self.assertFalse(self.ctrl(cmd,'check'))
        msg=dict(cmd,op='progress',active=False,paused=True,pct=1,received=9000,total=9000000000)
        self.t.dispatch(msg,None)
        self.assertEqual(self.t.slot_count(),4)
        self.assertFalse(self.ctrl(cmd,'paused'))
        self.cycle()
        self.assertEqual(self.phase(self.keys[5]),'waiting')
        self.db.execute("UPDATE tasks SET error='empty' WHERE h=?",(self.keys[5],))
        self.cycle()
        self.assertEqual(self.ctrl()['action'],'resume')
        self.t.dispatch(dict(msg,active=True,paused=False,received=9500),None)
        self.assertFalse(self.ctrl())
        self.assertEqual(self.t.slot_count(),5)
        self.assertEqual(self.t.row(cmd['h'])['tid'],cmd['tid'])

    def test_confirmed_residue_frees_slot_and_rechecks_without_delete(self):
        h=self.keys[0]
        reply=self.legacy(h)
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
            self.assertEqual(self.t.slot_count(),5)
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
        reply=self.legacy(self.keys[0])
        self.db.execute("DROP INDEX thunder_yield_state")
        self.db.execute("ALTER TABLE thunder_yields DROP COLUMN confirmed")
        self.db.execute("ALTER TABLE thunder_yields DROP COLUMN permit_received")
        notes=[]
        self.app.note=lambda task,detail,**kw:notes.append(detail)
        self.t=self.app.thunder=thunder.Thunder(self.app,self.cfg)
        jobs=self.t.dispatch(dict(op='poll',many=True,slowQueue=True),None)['jobs']
        self.assertEqual(jobs[0]['action'],'yieldReceipt')
        self.assertEqual(jobs[0]['permit'],reply['permit'])
        self.assertTrue(self.t.dispatch(reply,None)['accepted'])
        self.assertEqual(self.phase(self.keys[0]),'queued')
        self.assertIn('清理前无字节记录',notes[-1])

    def test_not_deleted(self):
        h=self.keys[1]
        reply=self.legacy(h)
        self.t.dispatch(dict(reply,deleted=False),None)
        self.assertEqual(self.t.row(h)['tid'],reply['tid'])
        self.assertEqual(self.phase(h),'waiting')
        self.report(h,0)
        self.assertFalse(self.run_for(h,600))

if __name__=='__main__':unittest.main()
