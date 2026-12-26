"""Restore only the generated CLI copy; never alter the upstream or media."""
import subprocess, hashlib
from pathlib import Path
source = subprocess.check_output(['git','-C','.upstream','show','0332ede337bebbfffacff65b03c429e0e06d7223:javdb_emby_scraper.py'])
copy = Path('scrape_cli.py')
copy.write_bytes(source)
print('original/restored',*[hashlib.sha256(b).hexdigest() for b in (source,copy.read_bytes())])
assert source == copy.read_bytes()
