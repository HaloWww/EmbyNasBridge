"""Probe reuse is limited to one verified split-video assembly."""
import json, sqlite3, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import thunder


class SplitProbes(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name).resolve()
        self.db=db=sqlite3.connect(':memory:',isolation_level=None)
        self.addCleanup(db.close)
        db.row_factory=sqlite3.Row
        db.execute('CREATE TABLE tasks(h TEXT,phase TEXT,error TEXT)')
        db.execute('CREATE TABLE events(h TEXT,level TEXT,detail TEXT)')
        self.app=SimpleNamespace(state=root,db=db,identity=thunder.Thunder.signature,
            replacement=lambda h:None,check_title=lambda *args:True,note=lambda *args:None,
            download_inventory=lambda *args:dict(entries={}))
        self.t=thunder.Thunder(self.app,dict(RESERVE_GIB='0'))
        h='a'*40
        self.task=dict(h=h,phase='waiting',code='TEST-123',src='LTX',mode='new')
        db.execute('INSERT INTO thunder_jobs(h,ready) VALUES(?,1)',(h,))
        self.t.prepare(h,root)
        self.folder=self.t.folder(h)
        self.folder.mkdir()
        self.paths=[self.folder/('TEST-123_%s.mp4'%i) for i in (1,2)]
        for i,p in enumerate(self.paths):
            p.write_bytes(b'fixture')
            db.execute('INSERT INTO thunder_parts VALUES(?,?,?)',(h,i,self.t.signature(p)))
        self.files=[dict(name=p.name,size=p.stat().st_size) for p in self.paths]
        self.probed=[]

    def probe(self,cmd,**kwargs):
        p=Path(cmd[-1])
        self.probed.append(p)
        n=1 if p in self.paths else 2
        v=dict(codec_type='video',codec_name='h264',width=1920,height=1080,
               extradata_hash='v',time_base='1/12000',duration=20*n,nb_frames=500*n)
        a=dict(codec_type='audio',codec_name='aac',extradata_hash='a',
               sample_rate=48000,duration=20*n,nb_frames=900*n)
        return dict(streams=[v,a],format=dict(duration=20*n))

    def run_assembly(self,probe):
        def mux(cmd,**kwargs):
            if cmd[-1]!='-':Path(cmd[-1]).write_bytes(b'merged')
        with patch('subprocess.check_output',side_effect=lambda *a,**kw:json.dumps(probe(*a,**kw))), \
                patch('subprocess.run',side_effect=mux), patch('os.fsync'):
            return self.t.assembled(self.task,self.folder,self.files,RuntimeError)

    def test_merge_checks_output_separately(self):
        result=self.run_assembly(self.probe)
        self.assertEqual(result.read_bytes(),b'merged')
        self.assertEqual(self.probed[:2],self.paths)
        self.assertEqual(len(self.probed),3)
        self.assertTrue(self.probed[-1].name.startswith('.joining-'))

    def test_split_rejects_truncated_audio(self):
        def truncated(cmd,**kw):
            data=self.probe(cmd,**kw)
            if Path(cmd[-1])==self.paths[1]:
                data['streams'][1]['duration']=1
            return data
        with self.assertRaises(RuntimeError):self.run_assembly(truncated)
        self.assertEqual(self.probed,self.paths)

    def test_split_reuses_header_and_checks_container_duration(self):
        def mismatch(cmd,**kw):
            data=self.probe(cmd,**kw)
            if Path(cmd[-1])==self.paths[1]:
                data['streams'][0]['width']=1280
                data['format']['duration']=2
            return data
        with self.assertRaises(RuntimeError):self.run_assembly(mismatch)
        self.assertEqual(self.probed,self.paths)
        self.assertFalse(self.db.execute('SELECT 1 FROM thunder_separate').fetchone())

    def test_bad_output_frame_count_falls_back_without_reprobing_inputs(self):
        def bad_frames(cmd,**kw):
            data=self.probe(cmd,**kw)
            if Path(cmd[-1]) not in self.paths:data['streams'][1]['nb_frames']-=1
            return data
        self.assertEqual(self.run_assembly(bad_frames),self.paths[0])
        self.assertEqual(len(self.probed),3)
        self.assertEqual(len(self.app.download_bundle['segments']),2)
        self.assertEqual(set(self.folder.iterdir()),set(self.paths))

    def test_changed_input_is_never_reused(self):
        def changed(cmd,**kw):
            data=self.probe(cmd,**kw)
            if Path(cmd[-1])==self.paths[1]:self.paths[0].write_bytes(b'changed input')
            return data
        with self.assertRaises(RuntimeError):self.run_assembly(changed)
        self.assertEqual(self.probed,self.paths)
        self.assertFalse(self.db.execute('SELECT 1 FROM thunder_separate').fetchone())
        self.assertFalse(self.db.execute('SELECT 1 FROM thunder_merges').fetchone())
