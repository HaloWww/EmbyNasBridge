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
ExecStartPre=/usr/bin/test -d {paths['LIBRARY']}
ExecStart=/usr/bin/python3 -B {base}/app/bridge.py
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

def install():
    if os.geteuid() or not sys.stdin.isatty():
        raise SystemExit('Run interactively with sudo')
    if any(p.exists() or p.is_symlink() for p in (unit,conf)) or subprocess.run(
            ['systemctl','cat',unit.name],capture_output=True).returncode == 0:
        raise SystemExit('Existing unit or environment file; refusing overwrite')
    token = getpass.getpass('Existing NAS Bridge token: ')
    key = getpass.getpass('Emby API key: ')
    if not all(re.fullmatch('[A-Za-z0-9_-]{32,256}',s) for s in (token,key)):
        raise SystemExit('Invalid credentials')
    session = requests.Session()
    session.trust_env = False
    session.post('http://192.168.8.10:8765/tasks',json={},allow_redirects=False,
                 headers={'Authorization':'Bearer '+token},timeout=10).raise_for_status()
    rows = session.get(params['EMBY']+'/Items',params={'Ids':params['EMBY_FOLDER_ID'],'Fields':'Path'},
                       headers={'X-Emby-Token':key},allow_redirects=False,timeout=15).json()['Items']
    if not any(x.get('Path')==params['EMBY_LIBRARY'] for x in rows):
        raise SystemExit('Emby folder mismatch')
    os.umask(0o077)
    created=[]
    try:
        for path,data in [(conf,''.join(f'{k}={v}\n' for k,v in dict(params,TOKEN=token,EMBY_KEY=key).items())),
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

if __name__=='__main__':
    check()
    if sys.argv[1:]==['--enable']:
        install()
