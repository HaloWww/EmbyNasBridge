"""Create a private patched CLI without editing the upstream checkout."""
from pathlib import Path
import hashlib, subprocess, difflib

rev = "0332ede337bebbfffacff65b03c429e0e06d7223"
file = "javdb_emby_scraper.py"
git = ["git", "-C", ".upstream"]
assert subprocess.check_output(git+["rev-parse","HEAD"]).decode().strip() == rev
src = subprocess.check_output(git+["show","HEAD:"+file]).decode()
hook = '''
def badge(image,force=False):
    if not force and os.getenv("BRIDGE_BADGE") != "LTX":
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
# Small square FC2 JPEGs can be valid below 10 KB. Validate decoded content.
start=out.index('        response = self.get(url, stream=True)',out.index('    def download('))
end=out.index('        logger.info(',start)
out=out[:start]+"""        with self.get(url, stream=True) as response:
            content_type = response.headers.get("Content-Type", "").lower()
            if content_type and not content_type.startswith("image/"):
                raise ScrapeError("封面地址没有返回图片")
            with destination.open("wb") as output:
                for chunk in response.iter_content(131072):
                    if output.tell()+len(chunk)>16*1024**2:
                        raise ScrapeError("封面文件过大")
                    output.write(chunk)
        try:
            with Image.open(destination) as img:
                if min(img.size)<160 or img.width*img.height>32000000:
                    raise ScrapeError("封面分辨率异常")
                img.load()
        except (OSError,ValueError,Image.DecompressionBombError) as exc:
            raise ScrapeError("封面图片无法解码") from exc
"""+out[end:]
for name,var in [('thumb','image'),('poster','poster')]:
    key = f'{var}.save(folder / "{name}.jpg"'
    assert out.count(key)==1
    out = out.replace(key,'badge('+var+')'+key[len(var):])
out=out.replace('    cover_url: str = ""','    cover_url: str = ""\n    originals: list[str] = field(default_factory=list)')
out=out.replace('        cover_url=cover,',"""        cover_url=cover,
        originals=cover_options(cover_node,url,cover,str(structured_image),meta_content(soup,'og:image')),""")
out=out.replace('def parse_detail(',r"""
def cover_options(node,url,cover,*extra):
    from urllib.parse import urlsplit
    candidates=list(extra)
    if node:
        candidates.extend(node.get(k) for k in ('data-original','data-large','data-full','data-zoom-image'))
        parent=node.find_parent('a')
        if parent:candidates.append(parent.get('href'))
        for k in ('srcset','data-srcset'):
            candidates.extend(part.split()[0] for part in node.get(k,'').split(',') if part.strip())
    result=[]
    for link in candidates:
        if not link:continue
        absolute=urljoin(url,link)
        parts=urlsplit(absolute)
        if (parts.scheme=='https' and parts.netloc==urlsplit(cover).netloc and absolute!=cover
            and re.search(r'\.(?:jpe?g|png|webp)$',parts.path,re.I) and absolute not in result):
            result.append(absolute)
    return result[-4:]

def best_cover(client,movie,dest):
    from PIL import ImageChops,ImageStat
    from urllib.parse import urlsplit
    client.download(movie.cover_url,dest)
    with Image.open(dest) as im:
        original=im.convert('RGB').resize((64,42))
        best=im.width*im.height
    urls=list(movie.originals)
    m=re.fullmatch(r'([A-Za-z]{2,10})-([0-9]{2,5})',movie.code)
    if m and movie.cover_url:
        key=m[1].lower()+m[2].zfill(5)
        urls.insert(0,'https://pics.dmm.co.jp/digital/video/'+key+'/'+key+'pl.jpg')
    tmp=dest.with_name('candidate')
    for url in urls:
        try:
            with requests.get(url,timeout=(3,5),allow_redirects=False,stream=True) as response:
                if response.status_code!=200 or not response.headers.get('Content-Type','').startswith('image/'):continue
                with tmp.open('wb') as output:
                    for chunk in response.iter_content(131072):
                        if output.tell()+len(chunk)>16*1024**2:raise ValueError('cover too large')
                        output.write(chunk)
            with Image.open(tmp) as im:
                pixels=im.width*im.height
                if pixels<best or pixels>32000000:continue
                if pixels==best and urlsplit(url).hostname!='pics.dmm.co.jp':continue
                diff=ImageChops.difference(im.convert('RGB').resize((64,42)),original)
                if max(ImageStat.Stat(diff).mean)>24:continue
            tmp.replace(dest)
            best=pixels
        except (requests.RequestException,OSError,ValueError,Image.DecompressionBombError):pass
        finally:tmp.unlink(missing_ok=True)

def parse_detail(""")
out=out.replace('client.download(movie.cover_url, cover)','best_cover(client,movie,cover)')
# Keep special prefixes intact in search, parsed metadata and cache IDs.
out=out.replace('    value = re.sub(r"(?<=[A-Z])(?=\\d)", "-", value)',r"""    value = re.sub(r'^FC2-?(?:PPV-?)?(\d{5,9})$',r'FC2-\1',value)
    value = re.sub(r'^(\d{0,4}[A-Z]{2,12})(\d{2,9})$',r'\1-\2',value) if not value.startswith('FC2-') else value""")
out=out.replace(r'[A-Za-z]{2,10}[-_ ]?\d{2,6}',r'(?i)(?<![A-Z0-9])(?:FC2[-_ ]?(?:PPV[-_ ]?)?\d{5,9}|\d{0,4}[A-Z]{2,12}[-_ ]?\d{2,9})(?![A-Z0-9])')
# Search cards often start with status badges rather than the catalog number.
out=out.replace('uid = link.select_one(".uid")',
                'uid = link.select_one(".video-title strong") or link.select_one(".uid") or link.select_one(".video-title")')
assert '.video-title strong' in out
out=out.replace('if compact_code(shown_code).startswith(wanted):',r"""if compact_code(shown_code)==wanted or re.match(r'(?i)^'+re.escape(code)+r'(?![a-z0-9])',shown_code):""")
assert 'FC2-' in out and 'compact_code(shown_code)==wanted' in out
Path('badge.patch').write_text(''.join(difflib.unified_diff(src.splitlines(True),out.splitlines(True),'a/'+file,'b/'+file)),encoding='utf8',newline='\n')
Path('scrape_cli.py').write_text(out,encoding='utf8',newline='\n')
print('source',rev,hashlib.sha256(src.encode()).hexdigest())
