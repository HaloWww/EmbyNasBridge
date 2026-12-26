"""Create a private patched CLI without editing the upstream checkout."""
from pathlib import Path
import hashlib, subprocess, difflib

rev = "0332ede337bebbfffacff65b03c429e0e06d7223"
file = "javdb_emby_scraper.py"
git = ["git", "-C", ".upstream"]
assert subprocess.check_output(git+["rev-parse","HEAD"]).decode().strip() == rev
src = subprocess.check_output(git+["show","HEAD:"+file]).decode()
hook = '''
def badge(image):
    if os.getenv("BRIDGE_BADGE") != "LTX":
        return image
    from PIL import ImageDraw, ImageFont
    out = image.copy()
    size = max(10, min(out.width, out.height) // 12)
    font = ImageFont.load_default(size=size)
    draw = ImageDraw.Draw(out)
    pad = size // 3
    w, h = draw.textbbox((0,0), "LTX", font=font, anchor="lt")[2:]
    draw.rounded_rectangle((pad,pad,w+3*pad,h+3*pad), radius=pad,
                           fill="#006957", outline="white")
    draw.text((2*pad,2*pad),"LTX",font=font,fill="white",anchor="lt")
    return out


'''
out = src.replace("def make_artwork(",hook+"def make_artwork(")
out = out.replace('    if not cookie:\n        parser.error("请设置 JAVDB_COOKIE，或使用 --cookie-file/--cookie")','    # Public pages may be available without a session.')
# Never attach the JavDB session to third-party artwork servers.
out=out.replace('self.session.headers["Cookie"] = cookie','self._bridge_cookie = cookie')
out=out.replace('                response = self.session.get(', """                from urllib.parse import urlsplit
                request_headers = {}
                if urlsplit(url).netloc == 'javdb.com' and urlsplit(url).scheme == 'https' and getattr(self,'_bridge_cookie',None):
                    request_headers['Cookie'] = self._bridge_cookie
                response = self.session.get(""").replace('url, timeout=self.timeout, allow_redirects=True, stream=stream','url, headers=request_headers, timeout=self.timeout, allow_redirects=True, stream=stream')
assert 'headers=request_headers' in out and 'self.session.headers["Cookie"]' not in out
for name,var in [('thumb','image'),('poster','poster')]:
    key = f'{var}.save(folder / "{name}.jpg"'
    assert out.count(key)==1
    out = out.replace(key,'badge('+var+')'+key[len(var):])
Path('badge.patch').write_text(''.join(difflib.unified_diff(src.splitlines(True),out.splitlines(True),'a/'+file,'b/'+file)),encoding='utf8',newline='\n')
Path('scrape_cli.py').write_text(out,encoding='utf8',newline='\n')
print('source',rev,hashlib.sha256(src.encode()).hexdigest())
