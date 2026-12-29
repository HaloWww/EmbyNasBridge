"""Run from the development checkout with the Linux dependencies on PYTHONPATH."""
import hashlib, pathlib,sys,subprocess,tempfile,zipfile,os,shlex
P=pathlib.Path
files='.gitignore README.md LICENSE THUNDER.md BridgeDesktop.cs launch.ps1 setup-runner.ps1 update-agent.ps1 menu.png agent-label.png manifest.json index.html agent.js test_agent.cjs test_http.py test_thunder.py test_cleanup.cjs thunder.py bridge.py panel.py panel.html preview_mode.py test_preview_mode.py test_safety.py test_panel.py prepare.py rollback.py badge.patch nas.user.js bridge.env.example nasbridge.service fnos_boot.py Install.cmd UpdateBrowser.cmd install_windows.py test_installer.py test_bridge.py test_ui.cjs test_tips.cjs verify.py'.split()
files.append('test_slow_queue.py')
record=P('verification.txt')
def readback(p):
    b=p.read_bytes()
    first=b.splitlines()[0].decode('utf8') if p.suffix not in ('.zip','.png') else repr(b[:4])
    return f'{p.name} | {p.absolute()} | {len(b)} | {hashlib.sha256(b).hexdigest()} | {first}'
def log(s):
    with record.open('a',encoding='utf8') as stream:print(s,file=stream)
record.write_text('Emby NAS Bridge 0.6.6 | Linux WSL | OpenAI assistant | Python + Node | offline integration\n')
log('PARENT_PATH PARENT_SHA256 NEXT_REVISION CANDIDATE_PATH = <未提供> (new project)')
log('Verification environment: '+sys.version)
def run(*cmd):
    r=subprocess.run(cmd,capture_output=True,text=True)
    log(f'$ {shlex.join(cmd)}\nstdout: {r.stdout}\nstderr: {r.stderr}\nexit={r.returncode}')
    print(cmd[0],cmd[1],r.returncode)
    r.check_returncode()
run('git','-C','.upstream','rev-parse','HEAD')
run('python3','prepare.py')
log(readback(P('scrape_cli.py')))
run('python3','rollback.py')
log(readback(P('scrape_cli.py')))
run('python3','prepare.py')
run('python3','scrape_cli.py','--help')
run('python3','test_bridge.py')
run('python3','test_panel.py')
run('python3','test_preview_mode.py')
run('python3','test_safety.py')
run('python3','test_slow_queue.py')
run(os.getenv('NODE','node'),'test_cleanup.cjs')
run(os.getenv('NODE','node'),'--check','nas.user.js')
run(os.getenv('NODE','node'),'test_ui.cjs')
run(os.getenv('NODE','node'),'test_tips.cjs')
with tempfile.TemporaryDirectory() as d:
    unit=P(d)/'nasbridge.service'
    unit.write_text(P(unit.name).read_text().replace('/opt/nasbridge/.venv/bin/python',sys.executable))
    run('systemd-analyze','verify',str(unit))
log('Offline simulation PASS; no live NAS, Thunder, Emby, LTX, or deployment verification. No media changed.')
log('source copy diff:\n'+P('badge.patch').read_text())
bundle=P('EmbyNasBridge.zip')
with zipfile.ZipFile(bundle,'w',zipfile.ZIP_DEFLATED) as z:
    for f in files:z.write(f)
with zipfile.ZipFile(bundle) as z:assert z.testzip() is None
log('file (relative) | absolute | bytes | SHA256 | first line or ZIP magic')
for name in files+['.upstream/javdb_emby_scraper.py','scrape_cli.py',bundle.name]:
    line=readback(P(name))
    log(line)
    if name==bundle.name:print(line)
if P('inspection.log').exists():
    log(readback(P('inspection.log')))
    log('PowerShell inspection and creation transcript (merged output):\n'+P('inspection.log').read_text())
log('record first line: '+record.open().readline().strip())
size=record.stat().st_size
msg='record final UTF-8 bytes: '
log(msg+str(size+len(msg)+len(str(size))+1))
print(readback(record))
