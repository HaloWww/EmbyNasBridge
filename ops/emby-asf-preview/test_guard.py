"""Offline command-level tests. Use a disposable copy of the launcher and fake tools."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent


class PreviewGuard(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.wrapper = self.root / 'guard'
        cc = os.environ.get('CC') or shutil.which('musl-gcc') or 'cc'
        subprocess.run([cc, '-Wall', '-Wextra', '-Werror', '-std=c11',
                        '-D_POSIX_C_SOURCE=200809L', '-DEMBY_BIN="' + str(self.root) + '/"',
                        str(HERE / 'guard.c'), '-lm', '-o', str(self.wrapper)], check=True)
        self.mock('ffmpeg', 'printf "%s\\n" "$@"')
        self.mock('ffprobe', 'printf "%s\\n" "$DURATION"')
        movie = self.root / "item's file 1.mp4"
        movie.touch()
        self.args = ['-f','asf','-threads','1','-skip_interval','10','-i','file:'+str(movie),
                     '-an','-sn','-vf','scale=w=320:h=180','-f','image2','-b:v','100M',
                     str(self.root / 'img_%05d.jpg')]

    def mock(self, name, cmd):
        p = self.root / name
        p.write_text('#!/bin/sh\n' + cmd + '\n')
        p.chmod(0o700)

    def call(self, args, duration='invalid', ok=True):
        result = subprocess.run([self.wrapper, *args], text=True, capture_output=True,
                                timeout=12, env=dict(os.environ, DURATION=duration))
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        return result.stdout.splitlines()

    def test_asf_rounds_partial_last_interval_up(self):
        for duration, count in [('3592.358000',360), ('4143.519',415),
                                ('20',2),('20.00001',3),('0.3',1)]:
            self.assertEqual(self.call(self.args,duration),
                             self.args[:-1]+['-frames:v',str(count),self.args[-1]])

    def test_never_changes_other_jobs(self):
        a = self.args
        for args in [['-version'], a[:1]+['mov']+a[2:], a[:4]+a[6:],
                     a[:-1]+['playback.ts'], a[:-1]+['-frames:v','8',a[-1]],
                     a[:7]+['https://example.invalid/movie']+a[8:],
                     a[:-1]+['-i','second',a[-1]]]:
            self.assertEqual(self.call(args),args)

    def test_no_unbounded_run_on_bad_header(self):
        for duration in ['N/A', '0', 'nan', 'inf', '-1', '9.2\n0.3', '1e40']:
            self.assertEqual(self.call(self.args,duration,ok=False),[])
        self.mock('ffprobe', 'exit 1')
        self.assertEqual(self.call(self.args,ok=False),[])

    def test_launch_changes_only_ffmpeg_and_handles_new_layout(self):
        vendor = self.root / 'vendor'
        launch = self.root / 'launch'
        script = (HERE / 'launch').read_text()
        script = script.replace('/opt/emby-server/bin/emby-server',str(vendor))
        script = script.replace('/usr/local/lib/emby-asf-preview/ffmpeg',str(self.wrapper))
        launch.write_text(script)
        launch.chmod(0o700)
        self.mock('vendor', """APP_DIR=/opt/emby-server
printf '%s\\n' -ffmpeg $APP_DIR/bin/ffmpeg -ffprobe $APP_DIR/bin/ffprobe""")
        args = subprocess.check_output([launch],text=True).splitlines()
        self.assertEqual(args,['-ffmpeg',str(self.wrapper),'-ffprobe','/opt/emby-server/bin/ffprobe'])
        self.mock('vendor','echo changed')
        self.assertEqual(subprocess.check_output([launch],text=True),'changed\n')


if __name__ == '__main__':
    unittest.main()
