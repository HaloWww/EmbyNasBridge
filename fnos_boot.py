"""Check or enable next-boot service on the existing fnOS installation."""
from pathlib import Path
import os, subprocess, tempfile, getpass, re, sys
import requests

base = Path('/vol1/1000/MAIN-SSD/EmbyNasBridge')
disk = Path('/vol00/HSH721414ALN6M0_VFG38XJD')
unit = Path('/etc/systemd/system/nasbridge.service')
conf = Path('/etc/nasbridge.env')
paths = dict(SSD=base/'downloads', QB_SSD=base/'downloads', STATE=base/'state',
             SCRATCH=base/'scratch', LIBRARY=disk/'JAV/EmbyNasBridge',
             STAGE=disk/'.EmbyNasBridge-stage')
params = dict(**paths, EMBY_LIBRARY='/vol2/1000/MAIN-HDD/HC620-1/JAV/EmbyNasBridge',
              EMBY_FOLDER_ID='30407', EMBY='http://127.0.0.1:8096/emby',
              QB='http://127.0.0.1:8085', QB_LOCAL='yes', POLL=10,
              BIND='192.168.8.10', PORT=8765)
template = f"""[Unit]
Description=Emby NAS Bridge
After=network-online.target
Wants=network-online.target
RequiresMountsFor=/vol1 {disk}
StartLimitIntervalSec=0

[Service]
User=wangzhendong
Group=Users
WorkingDirectory={base}
EnvironmentFile={conf}
Environment=PYTHONPATH={base}/deps:{base}/app/.upstream
ExecStart=/usr/bin/python3 -B {base}/app/web-v04/bridge.py
Restart=on-failure
RestartSec=20
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=full
UMask=0027

[Install]
WantedBy=multi-user.target
"""

def check():
    for p in paths.values():
        if not p.is_dir():
            raise SystemExit(f'Not mounted: {p}')
    if not (base/'app/bridge.py').is_file() or disk.stat().st_dev == base.stat().st_dev:
        raise SystemExit('Missing deployment or incorrect mount')
    with tempfile.TemporaryDirectory() as d:
        candidate = Path(d)/unit.name
        candidate.write_text(template)
        subprocess.run(['systemd-analyze','verify',str(candidate)],check=True)
    print('PASS: service template and mount checks')

def install(token=None,key=None,admin=None):
    if os.geteuid() or (not sys.stdin.isatty() and token is None):
        raise SystemExit('Run interactively with sudo')
    if unit.is_file() and conf.is_file() and not unit.is_symlink() and not conf.is_symlink() and unit.read_text()==template:
        if subprocess.run(['systemctl','is-enabled','--quiet',unit.name]).returncode==0:
            print('Already enabled')
            return
    if any(p.exists() or p.is_symlink() for p in (unit,conf)) or subprocess.run(
            ['systemctl','cat',unit.name],capture_output=True).returncode == 0:
        raise SystemExit('Existing unit or environment file; refusing overwrite')
    if not all((base/'app/web-v04'/name).is_file() for name in ('bridge.py','panel.py','panel.html','scrape_cli.py')):
        raise SystemExit('Missing staged web release')
    token = token or getpass.getpass('Existing NAS Bridge token: ')
    key = key or getpass.getpass('Emby API key: ')
    admin = admin or getpass.getpass('New panel password: ')
    if not re.fullmatch('[A-Za-z0-9_@.!+-]{12,128}',admin) or admin in (token,key):
        raise SystemExit('Invalid panel password')
    if not all(re.fullmatch('[A-Za-z0-9_-]{32,256}',s) for s in (token,key)):
        raise SystemExit('Invalid credentials')
    session = requests.Session()
    session.trust_env = False
    response=session.post('http://192.168.8.10:8765/tasks',json={},allow_redirects=False,
                 headers={'Authorization':'Bearer '+token},timeout=10)
    if response.status_code!=200 or not isinstance(response.json(),list):
        raise SystemExit('NAS token rejected')
    rows = session.get(params['EMBY']+'/Items',params={'Ids':params['EMBY_FOLDER_ID'],'Fields':'Path'},
                       headers={'X-Emby-Token':key},allow_redirects=False,timeout=15).json()['Items']
    if not any(x.get('Path')==params['EMBY_LIBRARY'] for x in rows):
        raise SystemExit('Emby folder mismatch')
    os.umask(0o077)
    created=[]
    try:
        for path,data in [(conf,''.join(f'{k}={v}\n' for k,v in dict(params,TOKEN=token,EMBY_KEY=key,PANEL_KEY=admin).items())),
                          (unit,template)]:
            with path.open('x') as f:
                created.append(path)
                f.write(data)
        unit.chmod(0o644)
        subprocess.run(['systemctl','daemon-reload'],check=True)
        subprocess.run(['systemctl','enable',unit.name],check=True)
        subprocess.run(['systemctl','is-enabled',unit.name],check=True)
    except BaseException:
        if unit in created:
            subprocess.run(['systemctl','disable',unit.name])
        for p in created:
            p.unlink()
        subprocess.run(['systemctl','daemon-reload'])
        raise
    print('Enabled for next boot; running process left untouched.')


def activate():
    import pwd, signal, time
    if subprocess.run(['systemctl','is-active','--quiet',unit.name]).returncode==0:
        return
    app=base/'app'
    expected=['/usr/bin/python3','-B',str(app/'bridge.py')]
    uid=pwd.getpwnam('wangzhendong').pw_uid
    for proc in Path('/proc').glob('[0-9]*'):
        try:
            if proc.stat().st_uid!=uid:continue
            with (proc/'cmdline').open('rb') as f:
                if f.read().split(b'\0')[:-1]!=[arg.encode() for arg in expected]:continue
            handle=os.pidfd_open(int(proc.name))
            try:
                if proc.stat().st_uid!=uid or (proc/'cmdline').read_bytes().split(b'\0')[:-1]!=[arg.encode() for arg in expected]:continue
                import sqlite3
                db=sqlite3.connect('file:'+str(paths['STATE']/'tasks.db')+'?mode=ro',uri=True)
                if db.execute("SELECT 1 FROM tasks WHERE phase NOT IN ('done','cancelled') LIMIT 1").fetchone():
                    raise SystemExit('Pending tasks; no interruption')
                db.close()
                signal.pidfd_send_signal(handle,signal.SIGTERM)
            finally:os.close(handle)
        except (FileNotFoundError,ProcessLookupError):continue
    subprocess.run(['systemctl','start',unit.name],check=True)
    for _ in range(20):
        try:
            if requests.get('http://192.168.8.10:8765/',timeout=2).status_code==200:return
        except requests.RequestException:pass
        time.sleep(.5)
    raise SystemExit('Panel not ready')

if __name__=='__main__':
    check()
    if sys.argv[1:]==['--enable']:
        install()
