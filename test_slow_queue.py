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
        self.assertEqual(current(),self.keys[:5])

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

    def test_refusal_and_shared_residue(self):
        h=self.keys[0]
        self.assertTrue(self.run_for(h,600))
        reply=self.permit(h)
        self.t.share=str(self.root)
        folder=self.root/h
        folder.mkdir()
        keep=folder/'unrelated.mp4'
        keep.write_bytes(b'keep')
        self.assertFalse(self.t.dispatch(reply,None)['accepted'])
        self.assertEqual(keep.read_bytes(),b'keep')
        self.assertEqual(self.phase(h),'waiting')
        keep.unlink()
        self.assertTrue(self.t.dispatch(reply,None)['accepted'])
        self.assertEqual(self.phase(h),'queued')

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
