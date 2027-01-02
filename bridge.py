"""NAS bridge: durable single writer, separate downloader and library mounts."""
import base64, ctypes, fcntl, hmac, json, os, re, shutil, sqlite3, subprocess, sys, time
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread, Lock, Event, BoundedSemaphore
from socketserver import ThreadingMixIn
from contextlib import contextmanager
import copy, datetime, tempfile, unicodedata
from urllib.parse import unquote
from thunder import Thunder, exchange, WriterBusy
import panel, secrets, hashlib, errno
from urllib.parse import urlsplit, parse_qs
from xml.etree import ElementTree
import requests

HOME = Path(__file__).resolve().parent
env = os.environ
gate = Lock()
CHECKPOINT_BYTES=512*1024**2
class Stop(Exception): pass
class Deferred(Stop): pass
VIDEO=('.mp4','.mkv','.avi','.mov','.m4v','.ts','.wmv','.webm','.iso','.m2ts','.mts','.vob','.flv','.rmvb','.mpg','.mpeg','.3gp','.asf','.m2v','.divx','.ogv','.mxf')
SUBS=('.srt','.ass','.ssa','.vtt','.sub','.idx')
ART=('movie.nfo','thumb.jpg','poster.jpg','fanart.jpg')

def uhd(w,h):
    return max(w,h)>=3840 or min(w,h)>=2160

def disc_header(path):
    # Inspect only the initial volume descriptors and directory metadata.
    with path.open('rb') as source:
        source.seek(32768)
        data=source.read(2*1024*1024)
    return (any(data[i+1:i+6] in (b'CD001',b'NSR02',b'NSR03') for i in range(0,65536,2048))
            and any(token in data for token in (b'VIDEO_TS',b'BDMV',b'B\0D\0M\0V',b'V\0I\0D\0E\0O\0_\0T\0S')))

def resolution(path):
    try:
        disc=Path(path).suffix.lower()=='.iso'
        res=subprocess.run(['ffprobe','-v','error','-protocol_whitelist','file,bluray' if disc else 'file','-select_streams','V',
            '-show_entries','stream=width,height','-of','json',('bluray:' if disc else '')+str(path)],capture_output=True,timeout=25,check=True)
        sizes=[(int(s['width']),int(s['height'])) for s in json.loads(res.stdout)['streams']
               if s.get('width') and s.get('height')]
        return max(sizes,key=lambda p:p[0]*p[1]) if sizes else None
    except (ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError):
        return None

def duration(path):
    try:
        result=subprocess.run(['ffprobe','-v','error','-protocol_whitelist','file',
            '-show_entries','format=duration','-of','csv=p=0',str(path)],
            capture_output=True,timeout=20,check=True)
        return float(result.stdout)
    except (ValueError,OSError,subprocess.SubprocessError):return None

def mark_quality(nfo,size):
    tree=ElementTree.parse(nfo)
    root=tree.getroot()
    for tag in root.findall('tag'):
        if (tag.text or '').strip().upper()=='4K':root.remove(tag)
    if uhd(*size):ElementTree.SubElement(root,'tag').text='4K'
    write_nfo(tree,nfo)

def media_tags(row):
    # Emby may return TagItems instead of Tags even when Fields includes Tags.
    names=[]
    for field in ('Tags','TagItems'):
        for value in row.get(field) or []:
            name=value.get('Name') if isinstance(value,dict) else value
            if isinstance(name,str) and name.strip():names.append(name.strip())
    return list(dict.fromkeys(names))

def version_tags(row):
    # The scraper also emits each genre as <tag>. Availability is not the file version.
    def compact(value):return ''.join(str(value).upper().split())
    genres={compact(x) for x in row.get('Genres') or []}
    hints=genres & {'LTX破解','LTX破解版'}
    return [tag for tag in media_tags(row) if compact(tag) not in hints]

def mark_ltx(nfo):
    tree=ElementTree.parse(nfo)
    root=tree.getroot()
    title=root.find('title')
    if title is None or not title.text:raise Stop('NFO 缺少标题')
    title.text=re.sub(r'(?:-LTX)+$','',title.text.strip(),flags=re.I)+'-LTX'
    if not any((x.text or '').upper()=='LTX' for x in root.findall('tag')):
        ElementTree.SubElement(root,'tag').text='LTX'
    write_nfo(tree,nfo)

def write_nfo(tree,nfo):
    tmp=nfo.with_name('.ltx-'+secrets.token_hex(8))
    try:
        with tmp.open('xb') as out:
            tree.write(out,encoding='utf-8',xml_declaration=True)
            out.flush()
            os.fsync(out.fileno())
        tmp.replace(nfo)
    finally:tmp.unlink(missing_ok=True)

def kirari_code(stem):
    m=re.fullmatch(r'Kirari Vol (\d{1,2}) [–-] [^()]+ \(MKD-(\d{2})\)',stem,re.I)
    return 'MKD-S'+m[2] if m and int(m[1])==int(m[2]) else None

TEN_MUSUME=re.compile(r'(?:4k688\.com@)?(\d{6})[-_](\d{2})-10MU',re.I)

def split_hint(stem):
    if TEN_MUSUME.fullmatch(stem):return False
    import unicodedata
    s=unicodedata.normalize('NFKC',stem).upper()
    s=re.sub(r'([\u3040-\u9fff])\s+VOL\.\d{2,3}\s+(?=[\u3040-\u9fff])',r'\1 ',s)
    if re.search(r'\d{2,}(?:[AB上下]|(?:PART|CD|DISC|DISK|VOL)\d+)(?:[._ -]|$)|\d{2,}[._ -]+(?:0|00|[1-9]\d)(?:[._ -]|$)',s):return True
    return bool(re.search(r'(?:^|[\W_])(?:CD|PART|DISC|DISK|VOL)[\W_]*\d+|第\s*\d+\s*[部分卷]|'
                          r'\d{2,9}[._ -]+(?:\(|\[)?0?[1-9](?:[\W_]|$)',s))

def grouped_parts(names):
    groups={}
    for name in names:
        path=Path(name)
        if name.startswith('.') or path.suffix.lower() not in VIDEO:continue
        match=re.fullmatch(r'(.+?)[ _.-]+(\d{1,2}|[AB]|上|下)(?:[ _.-]+LTX)?',path.stem,re.I)
        if match and filename_code(match[1]):
            groups.setdefault(match[1].casefold(),[]).append(name)
    return {n for group in groups.values() if len(group)>1 for n in group}

def filename_code(stem):
    import unicodedata
    if split_hint(stem):return None
    if match:=TEN_MUSUME.fullmatch(stem):return '-'.join(match.groups())
    text=unicodedata.normalize('NFKC',stem).upper()
    text=re.sub(r'(?<![A-Z0-9])FC2[-_ ]*(?:PPV[-_ ]*)?(\d{5,9})(?![A-Z0-9])',r'FC2-\1',text)
    pattern=r'(?<![A-Z0-9])(FC2|\d{0,4}[A-Z]{2,12})[-_ ]+(\d{2,9})(?![A-Z0-9])'
    codes=set(re.findall(pattern,text))
    # DMM zero padding is only accepted for an unambiguous compact filename.
    compact=re.fullmatch(r'(?:[^@]*@)?([A-Z]{2,10})(\d{3,5})',text)
    if not codes and compact and compact[1] not in ('UHD','HEVC','AVC','HDD','HDR','ISO','IMG','VID','MOV','MP','DVD'):
        prefix,num=compact.groups()
        codes.add((prefix,num[2:] if len(num)==5 and num.startswith('00') else num))
    if len(codes)!=1 or re.search(r'(?:^|[._ -])(?:CD|PART|DISC)\s*\d+',text):return None
    prefix,num=codes.pop()
    return prefix+'-'+num

def code_of(s):
    if isinstance(s,str):s=s.replace('_','-')
    if not isinstance(s,str) or not re.fullmatch(r'[A-Z0-9]{2,18}(?:-[A-Z0-9]{1,12}){1,3}',s):
        raise Stop('番号格式无效')
    return re.sub(r'^FC2-PPV-(\d{5,9})$',r'FC2-\1',s)

def catalog_alias(code):
    if re.fullmatch(r'JAC-\d{3}',code):return '390'+code
    if re.fullmatch(r'ENE-\d{3}',code):return '550'+code
    return code

def task_alias(p,code):
    alias=p.get('catalogCode')
    if alias is None:return None
    if (not panel.origin(p.get('origin')).startswith('https://javdb.com/v/')
            or not re.fullmatch(r'[A-Z]{2,12}-\d{2,6}',code)
            or not isinstance(alias,str) or not re.fullmatch(r'[1-9]\d{1,3}'+code,alias)
            or catalog_alias(code) not in (code,alias)):
        raise Stop('页面番号别名与任务不符')
    return alias

def resource_pattern(code,alias=None):
    # Numeric serials may be padded differently on JavDB and on disk.
    # Keep calendar IDs, FC2 and compound identifiers exact.
    if re.fullmatch(r'FC2-\d{5,9}',code):return r'FC2[-_. ]*(?:PPV[-_. ]*)?'+code[4:]
    m=re.fullmatch(r'([A-Z0-9]*[A-Z][A-Z0-9]*)-(\d{2,6})',code)
    alias=alias or catalog_alias(code)
    if m:
        prefix='(?:'+re.escape(alias[:-len(code)])+')?' if alias!=code else ''
        serial=r'[-_. ]*0*'+(m[2].lstrip('0') or '0')
        if re.fullmatch(r'[A-Z]{2,12}-\d{2,5}',code):
            serial='(?:'+serial+'|'+m[2].zfill(5)+'HHB)'
        return prefix+m[1]+serial
    return r'[-_. ]*'.join(code.split('-'))

def ltx_subtitle(url,code):
    if not isinstance(url,str) or len(url)>400:return None
    m=re.fullmatch(r'https://(?:www\.)?subtitlecat\.com/subs/[0-9]{1,10}/([a-z0-9_.@~() %\[\]-]+)-(zh-CN|zh-TW|zh-Hans|zh-Hant|zh|en|ja)\.srt',url,re.I|re.ASCII)
    if not m:return None
    def key(v):return re.sub('^FC2PPV','FC2',re.sub('[-_. ]','',v.upper()))
    stem=unquote(m[1]).lower()
    if not re.fullmatch(r'[a-z0-9_.@~() \[\]-]+',stem) or '..' in stem:return None
    stem=re.sub(r'^(?:[a-z]+(?: [a-z]+){1,4} ~ |[0-9]+\.com@)','',stem)
    stem=re.sub(r'(?:[ ._-]+(?:v\d{1,2}|ch|zh|\[zh\]|fixed|azer|whisper(?:jav)?|ja|u|\(extract from english\)))+$','',stem)
    if key(stem)!=key(code) and key(stem)!=key(catalog_alias(code)):return None
    return {'zh-cn':'zh-Hans','zh-tw':'zh-Hant','zh-hans':'zh-Hans','zh-hant':'zh-Hant'}.get(m[2].lower(),m[2].lower())

def fetch_srt(url,code):
    if not ltx_subtitle(url,code):raise ValueError()
    limit=2*1024*1024
    with requests.Session() as session:
        session.trust_env=False
        with session.get(url,timeout=(9,15),allow_redirects=False,stream=True) as r:
            if r.status_code!=200 or int(r.headers.get('Content-Length',0))>limit:raise ValueError()
            data=bytearray()
            deadline=time.monotonic()+25
            for chunk in r.iter_content(16384):
                if time.monotonic()>deadline or len(data)+len(chunk)>limit:raise ValueError()
                data.extend(chunk)
    text=data.decode('utf-8-sig')
    if ('\0' in text or re.search(r'(?i)<(?:!doctype|html|script|iframe|body)\b',text)
        or not re.search(r'(?m)^[0-9]{1,3}:[0-5]\d:[0-5]\d[,.]\d{3}[ \t]+-->[ \t]+[0-9]{1,3}:[0-5]\d:[0-5]\d[,.]\d{3}[ \t]*\r?\n[^\s]',text)):
        raise ValueError()
    return bytes(data)

def page_cover(value):
    # Page data is untrusted. Only fetch static cover paths, never arbitrary
    # destinations, query parameters, redirect targets or embedded credentials.
    if not isinstance(value,str) or len(value)>1100:return ''
    if not re.fullmatch(r'https://(?:c[0-9]{1,2}\.jdbstatic\.com/covers|(?:(?:img|cdn)\.)?javdb\.com|pics\.dmm\.co\.jp|ltxlib\.dpdns\.org)/[A-Za-z0-9_./~-]+\.(?:jpe?g|png|webp)',value,re.I|re.ASCII):return ''
    if any(part in ('','.','..') for part in urlsplit(value).path.split('/')[1:]):return ''
    return value

def clean_page(raw,code):
    if not isinstance(raw,dict):return {}
    def text(v,limit):
        if not isinstance(v,str) or len(v)>limit*2:return ''
        v=' '.join(unicodedata.normalize('NFKC',v).split())
        if len(v)>limit or re.search(r'[\x00-\x1f\ud800-\udfff\ufffe\uffff]|(?:https?|magnet|ed2k):|<[^>]+>',v,re.I):return ''
        return v
    def category(v):
        return '' if re.search(r'(?i)LTX|(?:^|\W)(?:4K|8K|UHD|2160P|4320P)(?:$|\W)',v) else v
    result={}
    for src in ('ltx','javdb'):
        item=raw.get(src)
        if not isinstance(item,dict):continue
        try:
            if code_of(item.get('code'))!=code:continue
        except Stop:continue
        info={'code':code}
        title=text(item.get('title'),480)
        prefix=re.match(r'^([A-Za-z0-9]{2,18}-(?:PPV-)?\d{2,9})\b',title,re.I)
        if prefix:
            if code_of(prefix[1].upper())!=code and not (src=='ltx' and prefix[1].upper()==catalog_alias(code)):continue
            title=title[prefix.end():].lstrip(' -:|')
        if title and not re.fullmatch(r'JavDB|LTX(?:Lib)?|加载中|影片详情|资源详情|破解版',title,re.I):info['title']=title
        for k in ('plot','director','maker','label','series'):
            v=text(item.get(k),1200 if k=='plot' else 100)
            if k=='plot' and v and re.search(r'javdb|ltxlib|影片資料庫|影片数据库|番[號号]搜磁[鏈链]|管理你的成人影片|分享你的想法|manageyouradultvideos|searchmagnet',re.sub(r'\s','',v),re.I):continue
            if k in ('label','series'):v=category(v)
            if v:info[k]=v
        for k in ('actors','genres'):
            values=item.get(k)
            if not isinstance(values,list):continue
            names=[text(name,80) for name in values[:20]]
            if k=='genres':names=[category(name) for name in names]
            names=list(dict.fromkeys(filter(None,names)))
            if names:info[k]=names
        date=text(item.get('date'),10)
        if re.fullmatch(r'(?:19|20)\d{2}-\d{2}-\d{2}',date):
            try:info['date']=datetime.date.fromisoformat(date).isoformat()
            except ValueError:pass
        runtime=item.get('runtime')
        if type(runtime)==int and 0<runtime<=1440:info['runtime']=runtime
        cover=page_cover(item.get('cover'))
        if cover:info['cover']=cover
        if len(info)>1:result[src]=info
    return result if len(json.dumps(result,ensure_ascii=False).encode())<=20000 else {}

def page_fields(page):
    # Fall back per field, not per site. Never use page tags to select a version.
    fields={**page.get('javdb',{}),**page.get('ltx',{})}
    for key in ('code','cover'):fields.pop(key,None)
    covers=list(dict.fromkeys(page[s]['cover'] for s in ('ltx','javdb') if s in page and page[s].get('cover')))
    return fields,covers

def overlay_page(nfo,code,fields):
    """Fill a partial page from scraper/cache results, retaining local-only tags."""
    if not fields:return
    tree=ElementTree.parse(nfo)
    root=tree.getroot()
    if root.findtext('id','').upper()!=code:raise Stop('元数据番号不符')
    def put(tag,value):
        if not value:return
        node=root.find(tag)
        if node is None:node=ElementTree.SubElement(root,tag)
        node.text=str(value)
    for k in ('plot','director','runtime','maker'):put(k,fields.get(k))
    put('studio',fields.get('maker'))
    if 'title' in fields:
        for k in ('title','originaltitle'):put(k,code+' '+fields['title'])
    if 'date' in fields:
        for k in ('releasedate','premiered'):put(k,fields['date'])
        put('year',fields['date'][:4])
    if 'actors' in fields:
        for node in root.findall('actor'):root.remove(node)
        for name in fields['actors']:
            actor=ElementTree.SubElement(root,'actor')
            ElementTree.SubElement(actor,'name').text=name
            ElementTree.SubElement(actor,'role').text='Actor'
    if 'genres' in fields:
        old=set(root.findall('genre'))
        names={n.text for n in old}
        for n in old:root.remove(n)
        for n in root.findall('tag'):
            if n.text in names and n.text not in ('4K','LTX'):root.remove(n)
        for name in fields['genres']:ElementTree.SubElement(root,'genre').text=name
    tags={n.text for n in root.findall('tag')}
    for name in [fields.get('series') or fields.get('label'),*fields.get('genres',[])]:
        if name and name not in tags:
            ElementTree.SubElement(root,'tag').text=name
            tags.add(name)
    write_nfo(tree,nfo)

def render_page(folder,code,page,attempts=None,allow_text=False):
    """Runs with the same isolated environment and artwork rules as scrape_cli."""
    from scrape_cli import Movie, make_artwork, write_nfo as make_nfo
    from PIL import Image
    fields,covers=page_fields(clean_page(page,code))
    if not fields.get('title') or not covers:return False
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        out=Path(tmp)
        source=out/'cover'
        for url in covers:
            try:
                if attempts is not None:
                    attempts.append('LTX' if page.get('ltx',{}).get('cover')==url else 'JavDB')
                with requests.get(url,stream=True,allow_redirects=False,timeout=(3,6)) as response:
                    if response.status_code!=200 or int(response.headers.get('Content-Length',0))>16*2**20:continue
                    with source.open('wb') as f:
                        for chunk in response.iter_content(65536):
                            if f.tell()+len(chunk)>16*2**20:raise ValueError('cover too large')
                            f.write(chunk)
                with Image.open(source,formats=('JPEG','PNG','WEBP')) as img:
                    if img.width*img.height>32000000:continue
                    if min(img.size)<160 and not (img.width>=256 and img.height>=144):continue
                    img.verify()
                make_artwork(source,out)
            except (requests.RequestException,ValueError,OSError,Image.DecompressionBombError,SyntaxError):
                continue
            make_nfo(Movie(code=code,**fields),out/'movie.nfo')
            for name in ART:(out/name).replace(folder/name)
            return True
        if allow_text and (fields.get('actors') or fields.get('date')):
            make_nfo(Movie(code=code,**fields),out/'movie.nfo')
            (out/'movie.nfo').replace(folder/'movie.nfo')
            return None  # validated text-only output
    return False

def terms_for(code):
    code=code_of(code)
    terms=[code.replace('-',sep) for sep in ('-','_',' ','')]
    if code.startswith('FC2-'):terms.insert(1,'FC2-PPV-'+code[4:])
    return list(dict.fromkeys(terms))

def infohash(url):
    if not isinstance(url,str) or not url.startswith('magnet:?'):
        raise Stop('需要磁力链接')
    ids=[xt[9:].upper() for xt in parse_qs(urlsplit(url).query).get('xt',[])
         if xt.lower().startswith('urn:btih:')]
    if len(ids)>1:raise Stop('磁力链接含多个种子编号，请选择单个资源')
    if ids:
        v=ids[0]
        if re.fullmatch('[A-Z2-7]{32}',v): return base64.b32decode(v).hex()
        if re.fullmatch('[A-F0-9]{40}',v): return v.lower()
    raise Stop('仅支持 BTIH 或混合种子')

def syncdir(p):
    fd=os.open(p,os.O_RDONLY|os.O_DIRECTORY)
    try: os.fsync(fd)
    finally: os.close(fd)

def remote(session,url,data=None,**args):
    r=session.request('POST' if data is not None else 'GET',url,data=data,
                      timeout=args.pop('timeout',(5,30)),allow_redirects=False,**args)
    if not 200<=r.status_code<300: raise Stop('接口 HTTP '+str(r.status_code))
    return r

# Limit outstanding request threads independently of the single media writer.
class PanelServer(ThreadingMixIn,HTTPServer):
    daemon_threads=True
    timeout=0.2
    request_queue_size=16
    def __init__(self,*a,**kw):
        self.slots=BoundedSemaphore(10)
        super().__init__(*a,**kw)
    def process_request(self,request,client_address):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        try:super().process_request(request,client_address)
        except BaseException:
            self.slots.release()
            raise
    def process_request_thread(self,*args):
        try:super().process_request_thread(*args)
        finally:self.slots.release()

class Bridge:
    def __init__(self):
        self.apply_lock=Lock()
        self.config_lock=Lock()
        self.control_lock=Lock()
        self.disk_cache_lock=Lock()
        self.subtitle_slots=BoundedSemaphore(2)
        self.subtitle_locks=[Lock() for _ in range(16)]
        self.wake=Event()
        self.revision=secrets.token_hex(16)
        self.settings=panel.load(env)
        self.state,self.ssd,self.lib,self.tmp=self.check_paths(env)
        self.lock=(self.state/'writer.lock').open('a')
        fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        self.db=sqlite3.connect(self.state/'tasks.db',check_same_thread=False,isolation_level=None)
        self.db.row_factory=sqlite3.Row
        self.db.execute('CREATE TABLE IF NOT EXISTS tasks(h TEXT PRIMARY KEY,code TEXT,src TEXT,mode TEXT,phase TEXT,error TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS ltx_subtitles(h TEXT PRIMARY KEY,url TEXT NOT NULL)')
        self.db.execute('DROP TRIGGER IF EXISTS forget_subtitle')
        self.db.execute('''CREATE TRIGGER IF NOT EXISTS delete_task_subtitle AFTER DELETE ON tasks
            BEGIN DELETE FROM ltx_subtitles WHERE h=OLD.h; END''')
        self.db.execute('CREATE TABLE IF NOT EXISTS page_metadata(h TEXT PRIMARY KEY,code TEXT NOT NULL,payload TEXT NOT NULL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS task_aliases(h TEXT PRIMARY KEY,alias TEXT NOT NULL)')
        self.db.execute('CREATE TRIGGER IF NOT EXISTS delete_alias AFTER DELETE ON tasks BEGIN DELETE FROM task_aliases WHERE h=OLD.h; END')
        self.db.execute('CREATE TABLE IF NOT EXISTS task_origins(h TEXT PRIMARY KEY,url TEXT NOT NULL)')
        self.db.execute('''CREATE TRIGGER IF NOT EXISTS delete_origin AFTER DELETE ON tasks
            BEGIN DELETE FROM task_origins WHERE h=OLD.h; END''')
        self.db.execute('DROP TRIGGER IF EXISTS forget_page')
        self.db.execute('''CREATE TRIGGER IF NOT EXISTS delete_task_page AFTER DELETE ON tasks
            BEGIN DELETE FROM page_metadata WHERE h=OLD.h; END''')
        self.db.execute('CREATE TABLE IF NOT EXISTS pending_artwork(h TEXT PRIMARY KEY,due INTEGER,tries INTEGER)')
        self.db.execute('''CREATE TRIGGER IF NOT EXISTS delete_task_art AFTER DELETE ON tasks
            BEGIN DELETE FROM pending_artwork WHERE h=OLD.h; END''')
        self.db.execute('CREATE TABLE IF NOT EXISTS deferred(h TEXT PRIMARY KEY,attempt INTEGER,due INTEGER,reason TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS replacements(h TEXT PRIMARY KEY,path TEXT,alias TEXT,signature TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS retirement(h TEXT PRIMARY KEY, manifest TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,h TEXT,code TEXT,stamp INTEGER,level TEXT,detail TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS clips(h TEXT PRIMARY KEY,old_id TEXT,records TEXT)')
        self.thunder=Thunder(self,env)
        self.progress={}
        self.index_full_due={}
        self.art_worker=None
        self.cookie_lock=Lock()
        self.cookie_result=None
        self.last_check=0
        self.session_state='尚未检测'
        self.cache_hits=0
        self.last_scrape='尚未刮削'
        self.next_probe=0
        self.next_prune=0
        self.catalog_lock=Lock()
        self.db.execute('CREATE INDEX IF NOT EXISTS tasks_code ON tasks(code)')
        self.db.execute("CREATE INDEX IF NOT EXISTS tasks_active_phase ON tasks(phase) WHERE error=''")
        self.db.execute('CREATE TABLE IF NOT EXISTS imports(h TEXT PRIMARY KEY,path TEXT,identity TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS inbox_copies(h TEXT PRIMARY KEY,name TEXT,identity TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS coexist(h TEXT PRIMARY KEY)')
        self.db.execute('CREATE TABLE IF NOT EXISTS moves(h TEXT PRIMARY KEY,stage TEXT,restored TEXT)')
        # Historical receipt table names are shared with existing Thunder jobs.
        self.db.execute('CREATE TABLE IF NOT EXISTS segment_copies(h TEXT,name TEXT,source TEXT,identity TEXT,PRIMARY KEY(h,name))')
        self.db.execute('CREATE TABLE IF NOT EXISTS qb_copies(h TEXT PRIMARY KEY,name TEXT,identity TEXT,source TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS checkpoints(h TEXT PRIMARY KEY,source TEXT,part TEXT,n INTEGER,sha TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS index_wait(h TEXT PRIMARY KEY,started INTEGER,due INTEGER,tries INTEGER)')
        self.db.execute('CREATE TABLE IF NOT EXISTS partials(h TEXT PRIMARY KEY,path TEXT,device INTEGER,inode TEXT,source TEXT)')
        self.db.execute('CREATE INDEX IF NOT EXISTS events_task ON events(h,id)')
        # Keep the six-column tasks table readable and writable by older releases.
        # Register each timestamp in the same statement as the task, even for
        # skipped or offline jobs which may have no progress log for a long time.
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS task_identity(h TEXT PRIMARY KEY,ticket TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS ignored_imports(h TEXT PRIMARY KEY);
            CREATE TRIGGER IF NOT EXISTS identity_insert AFTER INSERT ON tasks BEGIN
                INSERT OR REPLACE INTO task_identity VALUES(NEW.h,lower(hex(randomblob(16))));
            END;
            CREATE TRIGGER IF NOT EXISTS identity_relink AFTER UPDATE OF h ON tasks WHEN OLD.h!=NEW.h BEGIN
                DELETE FROM task_identity WHERE h=OLD.h;
                INSERT OR REPLACE INTO task_identity VALUES(NEW.h,lower(hex(randomblob(16))));
            END;
            CREATE TRIGGER IF NOT EXISTS identity_resubmit AFTER UPDATE OF phase ON tasks
                WHEN OLD.phase='cancelled' AND NEW.phase!='cancelled' BEGIN
                UPDATE task_identity SET ticket=lower(hex(randomblob(16))) WHERE h=NEW.h;
            END;
            CREATE TRIGGER IF NOT EXISTS identity_delete AFTER DELETE ON tasks BEGIN
                DELETE FROM task_identity WHERE h=OLD.h;
            END;
            INSERT OR IGNORE INTO task_identity SELECT h,lower(hex(randomblob(16))) FROM tasks;
            CREATE TABLE IF NOT EXISTS task_times(h TEXT PRIMARY KEY,created INTEGER,estimated INTEGER NOT NULL);
            CREATE TRIGGER IF NOT EXISTS task_time_insert AFTER INSERT ON tasks BEGIN
                INSERT OR REPLACE INTO task_times VALUES(NEW.h,CAST(strftime('%s','now') AS INTEGER),0);
            END;
            CREATE TRIGGER IF NOT EXISTS task_time_resubmit AFTER UPDATE OF phase ON tasks
                WHEN OLD.phase='cancelled' AND NEW.phase IN ('queued','skipped') BEGIN
                INSERT OR REPLACE INTO task_times VALUES(NEW.h,CAST(strftime('%s','now') AS INTEGER),0);
            END;
            CREATE TRIGGER IF NOT EXISTS task_time_delete AFTER DELETE ON tasks BEGIN
                DELETE FROM task_times WHERE h=OLD.h;
            END;
            -- Freeze the earliest retained log once, including NULL when there
            -- is no history. Later progress and log pruning must not move it.
            INSERT INTO task_times(h,created,estimated)
            SELECT t.h,MIN(e.stamp),COUNT(e.stamp)>0 FROM tasks t
                LEFT JOIN events e ON e.h=t.h AND typeof(e.stamp)='integer' AND e.stamp>0
                WHERE NOT EXISTS(SELECT 1 FROM task_times WHERE h=t.h) GROUP BY t.h;
        """)
        self.db.execute('CREATE INDEX IF NOT EXISTS moves_restored ON moves(restored)')
        self.db.execute('CREATE TABLE IF NOT EXISTS keep_both(h TEXT PRIMARY KEY)')
        self.db.execute('CREATE TABLE IF NOT EXISTS retired_files(h TEXT,name TEXT,claim TEXT,PRIMARY KEY(h,name))')
        self.db.execute('CREATE TABLE IF NOT EXISTS qb_manifest(h TEXT PRIMARY KEY,files TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS config_log(id INTEGER PRIMARY KEY,stamp INTEGER,detail TEXT)')
        self.observed={}
        self.next_scan=0
        self.watch_info='等待首次检查'
        self.e=requests.Session()
        self.e.trust_env=False
        self.e.headers.update({'X-Emby-Token':env['EMBY_KEY']})

    @staticmethod
    def check_paths(cfg):
        from types import SimpleNamespace
        obj=SimpleNamespace()
        obj.state,obj.ssd,obj.lib,obj.tmp=[
            Path(cfg[k]).resolve(strict=True) for k in ('STATE','SSD','LIBRARY','SCRATCH')]
        if any(not x.is_dir() for x in (obj.state,obj.ssd,obj.lib,obj.tmp)):
            raise Stop('目录不存在')
        if any(x==obj.lib or obj.lib in x.parents or x in obj.lib.parents
               for x in (obj.state,obj.ssd,obj.tmp)):
            raise Stop('媒体库需独立目录')
        roots=(obj.state,obj.ssd,obj.tmp)
        roots+=obj.lib,
        for key in ('WATCH_DIR','WATCH_NORMAL_DIR'):
            if not cfg.get(key):continue
            watch=Path(cfg[key]).resolve(strict=True)
            if not watch.is_dir() or not os.access(watch,os.R_OK|os.X_OK):raise Stop('导入目录不可读')
            roots+=watch,
        if any(a==b or a in b.parents or b in a.parents for i,a in enumerate(roots) for b in roots[i+1:]):
            raise Stop('导入、媒体库、缓存和下载目录不能相同或互相包含')
        if cfg.get('ALLOW_SHARED_DEVICE')!='yes' and any(x.stat().st_dev==obj.lib.stat().st_dev
                for x in (obj.ssd,obj.state,obj.tmp)): raise Stop('缓存和媒体盘不能同卷')
        return obj.state,obj.ssd,obj.lib,obj.tmp

    @contextmanager
    def reader(self):
        # Read requests never borrow the writer's SQLite connection or HTTP session.
        with self.config_lock:
            app=copy.copy(self)
            config=panel.current(env)
            app.db=sqlite3.connect((self.state/'tasks.db').as_uri()+'?mode=ro',uri=True,timeout=2)
            app.db.row_factory=sqlite3.Row
            app.e=requests.Session()
            app.e.trust_env=False
            app.e.headers['X-Emby-Token']=config['EMBY_KEY']
            app.read_env=config
            app.storage_owner=self
            app.deadline=time.monotonic()+8
        try:yield app,config
        finally:
            app.e.close()
            app.db.close()

    def emby(self,path,**kw):
        if hasattr(self,'deadline'):
            left=self.deadline-time.monotonic()
            if left<=0:raise Stop('Emby 查询超时')
            kw['timeout']=(min(2,left),min(5,left))
        return remote(self.e,getattr(self,'read_env',env)['EMBY'].rstrip('/')+'/'+path,**kw)

    def preview_mode(self,p):
        from preview_mode import configure, FLAG, has_schedule
        if p.get('revision')!=self.revision:raise Stop('设置已更新，请重新读取')
        target=getattr(self,'read_env',env)['EMBY_LIBRARY'].rstrip('/')
        def api(path,data=None):
            if data is None:return self.emby(path).json()
            self.emby(path,data=json.dumps(data),headers={'Content-Type':'application/json'})
        matches=[v for v in api('Library/VirtualFolders') if target and target in (v.get('Locations') or [])]
        if len(matches)!=1:raise Stop('入库目录必须唯一匹配 Emby 媒体库根目录')
        v=matches[0]
        key=str(v['ItemId'])
        current=v['LibraryOptions'].get(FLAG)
        mode='check'
        if 'scan' in p:
            if type(p['scan']) is not bool or p.get('id')!=key or p.get('before') is not current:
                raise Stop('媒体库或模式已变化，请重新读取')
            mode='scan' if p['scan'] else 'scheduled'
            if any(t.get('Key') in ('RefreshLibrary','RefreshChapterImages') and t.get('State')!='Idle'
                   for t in api('ScheduledTasks')):raise Stop('Emby 正在扫描或生成预览，请稍后再试')
        first=True
        def guarded(path,data=None):
            nonlocal first
            if first and path=='Library/VirtualFolders':
                first=False
                return [v]
            return api(path,data)
        try:scan,changed=configure(guarded,target,mode,key)
        except ValueError as e:raise Stop(str(e) if type(e) is ValueError else 'Emby 返回异常')
        warning=''
        if mode=='check':
            try:
                if not has_schedule(api('ScheduledTasks')):warning='没有有效的定时预览任务'
            except (Stop,requests.RequestException,ValueError):warning='未能确认预览任务计划'
        return dict(id=key,name=v['Name'],scan=scan,changed=changed,warning=warning)

    def check_library(self):
        self.check_after=time.monotonic()+300
        try:
            folders=self.emby('Library/VirtualFolders').json()
            paths=[Path(x) for item in folders for x in (item.get('Locations') or []) if x]
            target=Path(env['EMBY_LIBRARY'])
            mapped=target.resolve()
            ok=any(target==p or p in target.parents or mapped==p.resolve() or p.resolve() in mapped.parents for p in paths)
            self.library_warning='' if ok else 'Emby 没有扫描当前入库目录。请把这个目录加入 Emby 电影库，否则文件写完也不会显示。'
        except Exception:self.library_warning='无法确认 Emby 是否扫描当前目录。'

    def verify_item(self,h,primary_only=False):
        task=self.db.execute("SELECT * FROM tasks WHERE h=? AND phase IN ('done','indexing','cleanup')",(h,)).fetchone()
        if not task:raise Stop('找不到已写入的任务')
        dest=self.target(task)
        mark=dest/'.bridge'
        if dest.is_symlink() or mark.is_symlink() or not mark.is_file() or mark.read_text()!=h:raise Stop('目标文件夹已变更或影片已升级')
        plan=self.replacement(h)
        copy=self.inbox_copy(h,dest) if task['mode']=='inbox' and task['phase']=='indexing' else None
        if task['phase'] in ('indexing','cleanup') and task['mode']!='inbox':
            receipt=self.db.execute('SELECT * FROM qb_copies WHERE h=?',(h,)).fetchone()
            if receipt:
                copy=dest/receipt['name']
                if copy.parent!=dest or copy.is_symlink() or not copy.is_file() or self.identity(copy)!=receipt['identity']:
                    raise Stop('入库视频已变化，保留下载副本')
            elif task['phase']=='cleanup' or plan:
                raise Stop('旧任务缺少写入记录，保留下载副本，请手动核对')
        if plan and task['phase']=='indexing' and not copy:raise Stop('缺少新版写入凭据，拒绝清理原片')
        expected=Path(plan['alias']) if plan else Path(getattr(self,'read_env',env)['EMBY_LIBRARY'])/dest.name
        manifest=self.db.execute('SELECT files FROM qb_manifest WHERE h=?',(h,)).fetchone()
        bundle=json.loads(manifest[0]) if manifest else {}
        segments=bundle.get('segments',{})
        if segments:
            main=self.db.execute('SELECT name,identity FROM qb_copies WHERE h=?',(h,)).fetchone()
            if not main or main[0] not in segments:raise Stop('分段主文件凭据缺失')
            self.check_segments(h,dest,bundle,main[0])
            if self.identity(dest/main[0])!=main[1]:raise Stop('首段已变化')
            found={}
            for row in self.search_items(task['code'],'Path,MediaSources',primary_only):
                for src in row.get('MediaSources') or []:
                    path=Path(src.get('Path') or '')
                    if (not path.is_absolute() or path.name not in segments or
                            (path.parent!=expected and path.parent.resolve()!=dest.resolve())):continue
                    ticks=src.get('RunTimeTicks')
                    if (src.get('Size')==(dest/path.name).stat().st_size and type(ticks) is int and ticks>0 and
                        abs(ticks/10000000-segments[path.name][1])<=1):
                        found[path.name]=row['Id']
                if len(found)==len(segments):return dict(indexed=True,id=found[main[0]])
            return dict(indexed=False,present=bool(found),verified=len(found),total=len(segments))
        present=False
        for row in self.search_items(task['code'],'Path,MediaSources',primary_only):
            for src in row.get('MediaSources') or []:
                path=Path(src.get('Path') or '')
                file=dest/path.name
                if copy and file!=copy:continue
                stem=task['code']+('-LTX' if task['src']=='LTX' else '')
                if (path.is_absolute() and (path.parent==expected or path.parent.resolve()==dest.resolve())
                    and path.stem==stem and file.suffix.lower() in VIDEO
                    and not file.is_symlink() and file.is_file() and file.stat().st_size>0):
                    present=True
                    if src.get('Size')==file.stat().st_size:
                        merged=self.db.execute('SELECT duration FROM thunder_merges WHERE h=?',(h,)).fetchone()
                        ticks=src.get('RunTimeTicks')
                        if merged and (type(ticks) is not int or ticks<=0 or abs(ticks/10000000-merged[0])>1):continue
                        return {'indexed':True,'id':row['Id']}
        return {'indexed':False,'present':present}

    def catalog(self,cached):
        with self.catalog_lock:
            return self._catalog(cached)

    def _catalog(self,cached):
        if cached and time.monotonic()<getattr(self,'catalog_until',0):
            return self.catalog_items
        result=[]
        i=0
        while True:
            page=self.emby('Items',params=dict(Recursive='true',IncludeItemTypes='Movie,Video',
                Fields='Path,ProviderIds,Tags,Genres,MediaSources',StartIndex=i,Limit=500,EnableTotalRecordCount='true')).json()
            rows=page['Items']
            for row in rows:
                result.append(self.catalog_row(row))
            i+=len(rows)
            if i>=page['TotalRecordCount']:break
            if not rows:raise Stop('Emby 分页不完整')
        self.catalog_items=result
        self.catalog_until=time.monotonic()+90
        return result

    def matches(self,code,cached=False,rows=None):
        code=code_of(code)
        token=code.replace('-',r'[-_ ]?')
        if code.startswith('FC2-'):token='FC2[-_ ]?(?:PPV[-_ ]?)?'+code[4:]
        pattern=re.compile(r'(?<![A-Z0-9])'+token+r'(?![A-Z0-9])',re.I)
        ltx=re.compile(r'(?<![A-Z0-9])LTX(?![A-Z0-9])',re.I)
        hits=[]
        for item,values,sources,tags in (self.catalog(cached) if rows is None else rows):
            source_values=[str(name)+' '+str(path) for name,path in sources]
            if not any(pattern.search(str(v)) for v in (*values,*source_values)):continue
            tagged=any(ltx.search(str(v)) for v in (*values[:3],*tags,*source_values))
            hits.append(dict(id=item,name=values[0],ltx=tagged))
        return hits

    @staticmethod
    def catalog_row(row):
        path=Path(row.get('Path') or '')
        values=(row.get('Name',''),path.stem,path.parent.name,*(row.get('ProviderIds') or {}).values())
        sources=[(x.get('Name',''),x.get('Path','')) for x in row.get('MediaSources') or []]
        return row['Id'],values,sources,version_tags(row)

    def search_items(self,code,fields,primary_only=False):
        seen=set()
        for term in ([code_of(code)] if primary_only else terms_for(code)):
            start=0
            while True:
                page=self.emby('Items',params=dict(SearchTerm=term,Recursive='true',
                    IncludeItemTypes='Movie,Video',Fields=fields,
                    StartIndex=start,Limit=100,EnableTotalRecordCount='true')).json()
                rows=page['Items']
                for row in rows:
                    if row['Id'] not in seen:
                        seen.add(row['Id'])
                        yield row
                start+=len(rows)
                if start>=page.get('TotalRecordCount',start):break
                if not rows:raise Stop('Emby 搜索分页不完整')

    def candidates(self,code):
        return {row['Id']:self.catalog_row(row) for row in
                self.search_items(code,'Path,ProviderIds,Tags,Genres,MediaSources')}

    def initial_hits(self,code):
        # Share full catalog pages across a batch. Cached data never authorizes
        # deletion or a permanent skip. Confirm positives against the live library.
        hits=self.matches(code,True)
        fresh=self.matches(code,rows=self.candidates(code).values())
        if (hits and {x['id'] for x in hits}!={x['id'] for x in fresh}) or (not fresh and (self.lib/code).exists()):
            return self.matches(code)
        return fresh

    def status(self,code,refresh=False):
        candidates=self.candidates(code)
        hits=self.matches(code,rows=candidates.values())
        versions=set('LTX' if x['ltx'] else '普通版' for x in hits)
        for hit in hits:
            sources=candidates[hit['id']][2]
            if len(sources)>1 and any(not re.search(r'(?i)(?<![A-Z0-9])LTX(?![A-Z0-9])',str(x)) for x in sources):
                versions.add('普通版')
        owned=self.lib/code
        marker=owned/'.bridge'
        if marker.is_file() and not marker.is_symlink() and not owned.is_symlink():
            task=self.db.execute("SELECT src FROM tasks WHERE h=? AND code=? AND phase='done'",(marker.read_text(),code)).fetchone()
            if task and task['src']=='LTX':
                if len(hits)==1 and hits[0]['ltx'] and len(candidates[hits[0]['id']][2])<=1:versions.discard('普通版')
                versions.add('LTX')
        return dict(count=len(hits),versions=sorted(versions),ltx='LTX' in versions)

    def replacement(self,h):
        return self.db.execute('SELECT * FROM replacements WHERE h=?',(h,)).fetchone()

    def separate(self,h):
        return self.db.execute('SELECT 1 FROM coexist WHERE h=?',(h,)).fetchone() is not None

    def independent(self,h):
        return self.db.execute('SELECT 1 FROM keep_both WHERE h=?',(h,)).fetchone() is not None

    def indexed_uhd(self,hits):
        if len(hits)!=1 or hits[0]['ltx']:return False
        item=str(hits[0]['id'])
        rows=self.emby('Items',params=dict(Ids=item,Fields='Path,Tags,Genres,MediaStreams,MediaSources')).json()['Items']
        if len(rows)!=1 or str(rows[0]['Id'])!=item:return False
        row=rows[0]
        if '4K' in media_tags(row):return True
        for source in [row]+(row.get('MediaSources') or []):
            for stream in source.get('MediaStreams') or []:
                if stream.get('Type')=='Video' and uhd(int(stream.get('Width') or 0),int(stream.get('Height') or 0)):return True
        path=Path(row.get('Path') or '')
        size=self.dimensions(path) if path.is_absolute() and path.is_file() and not path.is_symlink() else None
        return bool(size and uhd(*size))

    def dimensions(self,path):
        probes=getattr(self,'step_probes',None)
        if probes is None:return resolution(path)
        signature=self.identity(path)
        if signature not in probes:
            size=resolution(path)
            if signature!=self.identity(path):raise Stop('探测期间影片变化，停止处理')
            probes[signature]=size
        return probes[signature]

    def protected(self,path,row):
        # A positive hint is sufficient to protect, never sufficient to tag the incoming video.
        if re.search(r'(?i)(?<![a-z0-9])(?:4k|8k|2160p|4320p|uhd)(?![a-z0-9])',
                     str([path.name,path.parent.name,media_tags(row),row.get('Name'),[x.get('Name') for x in row.get('MediaSources') or []]])):return True
        for src in [row]+(row.get('MediaSources') or []):
            for stream in src.get('MediaStreams') or []:
                if stream.get('Type')=='Video' and uhd(int(stream.get('Width') or 0),int(stream.get('Height') or 0)):return True
        size=self.dimensions(path)
        return not size or uhd(*size)

    @staticmethod
    def titled_original(raw,code):
        # A descriptive filename needs independent identifiers in the matching NFO.
        if not re.match(re.escape(code)+r'\s+\S',raw.stem,re.I):return False
        if filename_code(raw.stem)!=code:return False
        nfo=raw.with_suffix('.nfo')
        try:
            if nfo.is_symlink() or not nfo.is_file() or nfo.stat().st_size>8*1024**2:return False
            root=ElementTree.parse(nfo)
            return all(root.findtext(k,'').strip().upper()==code for k in ('id','num'))
        except (OSError,ElementTree.ParseError):return False

    def ordinary(self,code,hits):
        if env.get('LTX_REPLACE')!='yes' or len(hits)!=1 or hits[0]['ltx']:
            raise Stop('已跳过：策略关闭、已有 LTX 或匹配不唯一')
        item=str(hits[0]['id'])
        rows=self.emby('Items',params=dict(Ids=item,StartIndex=0,Limit=2,Fields='Path,MediaSources,Tags,Genres,MediaStreams')).json()['Items']
        if len(rows)!=1 or str(rows[0]['Id'])!=item:raise Stop('Emby 条目已变更')
        row=rows[0]
        sources=row.get('MediaSources') or []
        raw=Path(row.get('Path') or '')
        if len(sources)!=1 or sources[0].get('Path')!=str(raw) or not raw.is_absolute():
            raise Stop('不覆盖多版本或无法核对路径的影片')
        if len(version_tags(row))!=len(media_tags(row)):
            raise Stop('原版带有 LTX 类别，文件版本不明确，不自动覆盖')
        if re.search(r'(?i)(?<![a-z0-9])ltx(?![a-z0-9])',str([row.get('Name'),media_tags(row),sources[0].get('Name'),str(raw)])):
            raise Stop('已有 LTX，不覆盖')
        if raw.is_symlink() or not raw.is_file():raise Stop('原片路径异常')
        if self.protected(raw,row):return None
        roots=[]
        for group in self.emby('Library/VirtualFolders').json():
            paths=[Path(x).resolve() for x in group.get('Locations') or [] if x]
            if self.lib in paths:roots.extend(paths)
        dest=raw.parent.resolve(strict=True)
        pattern=re.escape(code)+r'(?: *\[[^\[\]]{1,32}\])?'
        if (dest.parent not in roots or raw.is_symlink() or raw.parent.is_symlink()
            or not re.fullmatch(pattern,dest.name,re.I) or not (re.fullmatch(pattern,raw.stem,re.I) or self.titled_original(raw,code))
            or raw.suffix.lower() not in VIDEO
            or not raw.is_file() or not os.access(dest.parent,7)
            or (dest!=self.lib/code and (self.lib/code).exists())):
            raise Stop('普通版不是当前媒体库中可安全替换的独立目录')
        marker=dest/'.bridge'
        if marker.exists() and not self.upgradable(dest,code):raise Stop('原目录不是已完成的普通版')
        entries=[]
        for x in sorted(dest.iterdir()):
            if (x.is_symlink() or not x.is_file() or (x.name not in (raw.name,'.bridge') and
                x.suffix.lower() not in ('.jpg','.jpeg','.png','.webp','.nfo','.srt','.ass','.ssa','.vtt','.sub','.idx'))):
                raise Stop('原目录有其他视频或未知内容，不覆盖')
            entries.append((x.name,self.identity(x)))
        return str(dest),str(raw.parent),json.dumps([item,self.identity(dest),entries])

    def target(self,t):
        plan=self.replacement(t['h'])
        if plan:return Path(plan['path'])
        if self.independent(t['h']):return self.lib/(t['code']+' - '+t['src']+'-'+t['h'][:10])
        if self.separate(t['h']):return self.lib/(t['code']+(' - LTX' if t['src']=='LTX' else ' - 4K'))
        return self.lib/(t['code']+(' - '+t['src']+'-'+t['h'][:10] if t['mode']=='version' else ''))

    def store_page(self,h,code,raw):
        page=self.load_page(h,code)
        for site,fields in clean_page(raw,code).items():
            page.setdefault(site,{}).update(fields)
        page=clean_page(page,code) or self.load_page(h,code)
        if page:
            self.db.execute('INSERT OR REPLACE INTO page_metadata VALUES(?,?,?)',
                            (h,code,json.dumps(page,ensure_ascii=False,separators=(',',':'))))

    def load_page(self,h,code):
        row=self.db.execute('SELECT payload FROM page_metadata WHERE h=? AND code=?',(h,code)).fetchone()
        if row:
            try:return clean_page(json.loads(row[0]),code)
            except (ValueError,RecursionError):pass
        return {}

    def subtitle_file(self,h,code,url):
        # Key the cache to both the task and the exact link, including on retry.
        if not re.fullmatch('[a-f0-9]{40}',h) or not ltx_subtitle(url,code):raise ValueError()
        with self.subtitle_locks[int(h[0],16)]:
            if not self.db.execute("SELECT 1 FROM tasks WHERE h=? AND phase!='cancelled'",(h,)).fetchone():raise ValueError('task removed')
            d=self.state/h
            d.mkdir(exist_ok=True)
            if d.is_symlink():raise ValueError()
            out=d/('subtitle-'+hashlib.sha256(url.encode()).hexdigest()+'.srt')
            if out.is_symlink():raise ValueError()
            if out.is_file() and 0<out.stat().st_size<=2*1024*1024:return out
            data=fetch_srt(url,code)
            with tempfile.NamedTemporaryFile(dir=d,delete=False) as f:
                tmp=Path(f.name)
                try:
                    f.write(data)
                    f.flush()
                    os.replace(tmp,out)
                finally:tmp.unlink(missing_ok=True)
            return out

    def prefetch_subtitle(self,h,code,url):
        # A busy worker or transient failure falls back to fetching at publication.
        if not self.subtitle_slots.acquire(False):return
        def worker():
            try:
                try:self.subtitle_file(h,code,url)
                except (requests.Timeout,requests.ConnectionError):
                    time.sleep(1)
                    self.subtitle_file(h,code,url)
            except (ValueError,OSError,requests.RequestException):pass
            finally:self.subtitle_slots.release()
        try:Thread(target=worker,daemon=True).start()
        except RuntimeError:self.subtitle_slots.release()

    def add_subtitle(self,t,stem,files):
        row=self.db.execute('SELECT url FROM ltx_subtitles WHERE h=?',(t['h'],)).fetchone()
        if not row:return
        lang=ltx_subtitle(row[0],t['code'])
        if not lang:return
        try:source=self.subtitle_file(t['h'],t['code'],row[0])
        except (ValueError,OSError,requests.RequestException):
            self.note(t,'LTX 字幕获取失败或格式异常，继续入库',level='warn')
            return
        name=f'{stem}.{lang}.srt'
        for n,path in files.items():
            if n.lower().endswith('.srt') and path.stat().st_size==source.stat().st_size and self.file_hash(path)==self.file_hash(source):
                self.note(t,'已有相同字幕，不重复保存')
                return
        names={n.casefold() for n in files}
        i=0
        while name.casefold() in names:
            i+=1
            name=f'{stem}.SubtitleCat{i if i>1 else ""}.{lang}.srt'
        files[name]=source
        cues=source.read_bytes().count(b'-->')
        self.note(t,f'附加 LTX 字幕 {name}，共 {cues} 条')
        if cues<20:self.note(t,'字幕条数较少，可能只包含部分对白，请核对时间轴',level='warn')

    @staticmethod
    def download_link(p,*,replacement=False):
        c=code_of(p['code'])
        alias=task_alias(p,c)
        ed=p.get('ed2k')
        if ed is not None:
            from urllib.parse import quote
            m=re.fullmatch(r'ed2k://\|file\|([^|]{1,2048})\|([1-9]\d{0,11})\|([0-9a-fA-F]{32})\|(?:[hH]=[A-Za-z2-7]{32}\|)?/',ed if isinstance(ed,str) else '')
            if not m or p.get('magnet') or int(m[2])>=120*2**30:raise Stop('ED2K 链接格式或大小错误')
            name=unquote(m[1],errors='strict')
            pattern=resource_pattern(c,alias)
            if (name.startswith('.') or re.search(r'[\x00-\x1f\x7f"<>|:*/?\\]|%[a-fA-F0-9]{2}',name)
                or len(name.encode())>240 or Path(name).suffix.lower() not in VIDEO
                or not re.search(r'(?i)(?<![A-Z0-9])'+pattern+r'(?![A-Z0-9])',name)):
                raise Stop('ED2K 文件名或番号不匹配')
            ed='ed2k://|file|'+quote(name,safe='')+'|'+m[2]+'|'+m[3].lower()+'|/'
            h=hashlib.sha256(('ed2k:'+m[3].lower()+':'+m[2]).encode()).hexdigest()[:40]
        else:
            h=infohash(p['magnet'])
            if replacement or 'replace' in p:
                # A bare infohash is valid. Reject contradictory display names
                # before authorizing removal of an existing download.
                for name in parse_qs(urlsplit(p['magnet']).query).get('dn',[]):
                    name=unicodedata.normalize('NFKC',name)
                    if re.search(r'(?i)(?<![a-z0-9])'+resource_pattern(c,alias)+r'(?![a-z0-9])',name):continue
                    if re.fullmatch(r'(?i)(?:movie|video|part|disc|cd|sample)[- _]\d+(?:\.\w+)?',name):continue
                    if not filename_code(name) and not re.fullmatch(r'\d{6}-\d{3}',c):continue
                    try:Bridge.check_title({'code':c},Path(name+'.mp4'))
                    except Stop:raise Stop('磁力链接名称与任务番号不符，请核对后再换链')
        return c,h,ed

    def remove_task(self,p):
        """Called under apply_lock. Only the exact task shown in the panel may be removed."""
        h=p.get('h')
        if not isinstance(h,str) or not re.fullmatch('[0-9a-f]{40}(?:[0-9a-f]{24})?',h):
            raise Stop('任务标识无效')
        with gate,self.thunder.lock:
            if getattr(self,'running_h',None)==h or not self.thunder.writer.acquire(False):
                raise Stop('正在写入文件，请稍后再删除')
            try:
                lock=self.subtitle_locks[int(h[0],16)]
                if not lock.acquire(False):raise Stop('正在保存字幕，请稍后再删除')
                try:return self._remove_task(p,h)
                finally:lock.release()
            finally:self.thunder.writer.release()

    def _remove_task(self,p,h):
        db=self.db
        t=db.execute("""SELECT t.*,i.ticket,j.nonce,j.tid,j.files,s.uri,s.authorized,s.ack
            FROM tasks t JOIN task_identity i USING(h)
            LEFT JOIN thunder_jobs j USING(h) LEFT JOIN thunder_source s USING(h)
            WHERE t.h=?""",(h,)).fetchone()
        if (not t or p.get('confirm') is not True or
            any(p.get(k)!=t[k] for k in ('ticket','phase','code','src')) or p.get('tid')!=(t['tid'] or '')):
            raise Stop('任务已变化，请刷新后重新确认删除')
        if db.execute("SELECT 1 FROM thunder_yields WHERE h=? AND state='issued'",(h,)).fetchone() or db.execute(
                "SELECT 1 FROM thunder_pauses WHERE h=? AND state NOT IN ('manual','paused')",(h,)).fetchone():
            raise Stop('正在确认让位或恢复，请稍后再删除')
        if t['authorized'] and t['ack'] in (0,2):raise Stop('正在等待入库清理回执，请稍后再删除')
        if not t['tid'] and t['nonce'] and db.execute(
                'SELECT 1 FROM thunder_offers WHERE h=? AND nonce=?',(h,t['nonce'])).fetchone():
            raise Stop('迅雷创建结果尚未确认，已保留任务以免丢失下载记录')
        # A library backup or a moved source must never be mistaken for disposable work.
        if t['phase'] not in ('done','skipped') and any(db.execute('SELECT 1 FROM '+name+' WHERE h=?',(h,)).fetchone()
                for name in ('moves','retirement','retired_files','thunder_merge_pending')):
            raise Stop('存在尚未核对的原片、合并或迁移记录，先完成恢复再删除')
        ticket=db.execute("SELECT * FROM thunder_deletions WHERE h=? AND nonce=? AND tid=?",
                          (h,t['nonce'],t['tid'])).fetchone()
        if ticket and ticket['state']=='pending':return dict(pending=True)
        if ticket and ticket['state']=='residue' and (not self.thunder.share or not self.thunder.cleared_folder(h)):
            raise Stop('迅雷已移除任务，但下载目录仍有文件，请先核对残留文件')
        native=bool(t['tid'] and t['ack']!=1 and (not ticket or ticket['state'] not in ('deleted','missing','residue')))
        if native and (not self.thunder.key or t['ack'] is None):
            raise Stop('缺少迅雷绑定信息，无法安全删除下载')
        if not native and self.thunder.share and t['nonce'] and not self.thunder.cleared_folder(h):
            raise Stop('下载目录仍有文件，无法确认所属迅雷任务，已保留')
        if db.execute("SELECT 1 FROM thunder_jobs WHERE tid=? AND h<>?",(t['tid'] or None,h)).fetchone():
            raise Stop('迅雷任务编号与其他记录冲突，已保留')
        # Validate the entire disposable set before requesting any deletion.
        stage=self.stage_dir(t)
        if os.path.lexists(stage):
            if stage.resolve()!=stage or not stage.is_dir() or any(x.name!='.part' for x in stage.iterdir()):
                raise Stop('存在未核对的发布文件或原版备份，已保留')
            if os.path.lexists(stage/'.part') and not db.execute('SELECT 1 FROM partials WHERE h=?',(h,)).fetchone():
                raise Stop('存在无归属断点，已保留')
        work=self.removal_files(t)
        if native:
            db.execute('SAVEPOINT remove_request')
            try:
                Thunder.remember_retired(db,h,'delete-bridge-record')
                db.execute("UPDATE tasks SET phase='cancelled',error='' WHERE h=?",(h,))
                db.execute("DELETE FROM thunder_pauses WHERE h=?",(h,))
                db.execute("DELETE FROM thunder_deletions WHERE h=? AND nonce=? AND tid=?",(h,t['nonce'],t['tid']))
                Thunder.queue_delete(db,h,t['nonce'],t['tid'],t['code'],bool(t['uri']),historical=3)
            except BaseException:
                db.execute('ROLLBACK TO remove_request')
                raise
            finally:db.execute('RELEASE remove_request')
        else:
            if db.execute('SELECT 1 FROM partials WHERE h=?',(h,)).fetchone():self.discard_part(t)
            if ticket and self.thunder.share:
                root=self.thunder.local_root()/h
                if root.is_dir() and root.resolve()==root:
                    for folder,_,_ in os.walk(root,topdown=False):
                        try:Path(folder).rmdir()
                        except OSError:pass
            if stage.is_dir():stage.rmdir()
            for folder,entries in work:
                for path,sig in entries:
                    if path.resolve()!=path or self.removal_signature(path,h)!=sig:raise Stop('临时文件已变化，停止清理')
                    path.unlink()
                folder.rmdir()
            db.execute('SAVEPOINT remove_record')
            try:
                if t['mode']=='inbox':db.execute('INSERT OR IGNORE INTO ignored_imports VALUES(?)',(h,))
                if ticket and ticket['state']=='residue':
                    db.execute("UPDATE thunder_deletions SET state='deleted' WHERE token=?",(ticket['token'],))
                # Keep retirement receipts and link history for stale-ID and duplicate protection.
                for name in ('thunder_pauses','thunder_yields','thunder_offers','thunder_creations',
                        'thunder_sizes','thunder_jobs','thunder_space','thunder_source','thunder_targets',
                        'thunder_local','thunder_parts','thunder_merges','thunder_merge_pending','thunder_separate',
                        'replacements','retirement','retired_files','clips','coexist','keep_both','events',
                        'imports','inbox_copies','moves','segment_copies','qb_copies','qb_manifest',
                        'index_wait','deferred','checkpoints','partials','tasks'):
                    db.execute('DELETE FROM '+name+' WHERE h=?',(h,))
            except BaseException:
                db.execute('ROLLBACK TO remove_record')
                raise
            finally:db.execute('RELEASE remove_record')
        self.progress.pop(h,None)
        self.thunder.samples.pop(h,None)
        self.thunder.leases.pop(h,None)
        self.thunder.holds.discard(h)
        self.thunder.local_dirty=True
        self.thunder.agent_signal.set()
        self.wake.set()
        return dict(pending=native,deleted=not native)

    def removal_signature(self,path,h):
        # Relinking can leave a second hard link to the same cached subtitle.
        # Unlink only this entry inside the private cache. Receive files stay single-link.
        if (path.parent==self.state/h and path.is_file() and not path.is_symlink()
                and re.fullmatch('subtitle-[a-f0-9]{64}[.]srt',path.name)):
            return self.identity(path)
        return self.thunder.signature(path)

    def removal_files(self,t):
        h=t['h']
        result=[]
        def check(root,identify):
            if not os.path.lexists(root):return
            if root.resolve()!=root or not root.is_dir():raise Stop('临时目录异常，已保留')
            entries=[]
            for path in root.iterdir():
                if path.is_symlink() or not path.is_file():raise Stop('临时目录有未识别文件，已保留')
                sig=self.removal_signature(path,h)
                if not identify(path,sig):raise Stop('临时文件与清单不匹配，已保留')
                entries.append((path,sig))
            result.append((root,entries))
        check(self.state/h,lambda p,s:p.name in (*ART,'ready','empty.toml') or re.fullmatch('subtitle-[a-f0-9]{64}[.]srt',p.name))
        if t['nonce']:
            signed={r[0]:r[1] for r in self.db.execute('SELECT idx,sig FROM thunder_parts WHERE h=?',(h,))}
            files=json.loads(t['files'] or '[]')
            names={name:signed.get(i) for i,f in enumerate(files) for name in (f['name'],'.part-'+str(i))}
            def owned(path,sig):
                if path.name=='.ignore':return path.stat().st_size==0
                return names.get(path.name)==sig
            check(self.thunder.folder(h),owned)
        return result

    def finish_removals(self):
        # A crash or lost HTTP reply must not issue a second native delete.
        jobs=self.db.execute("""SELECT d.token,t.h,t.code,t.phase,t.src,j.tid,i.ticket FROM thunder_deletions d
            JOIN thunder_jobs j USING(h,nonce,tid) JOIN tasks t USING(h) JOIN task_identity i USING(h)
            WHERE d.historical=3 AND (d.state IN ('deleted','missing') OR
                (d.state='residue' AND d.stamp>=strftime('%s','now')-120)) AND t.phase='cancelled'""").fetchall()
        for job in jobs:
            try:
                if self.thunder.share and not self.thunder.cleared_folder(job['h']):continue
                self.remove_task(dict(job,confirm=True))
            except (Stop,ValueError,RuntimeError,OSError,sqlite3.Error):
                self.db.execute("UPDATE thunder_deletions SET state='residue' WHERE token=?",(job['token'],))

    def resolve_empty(self,p):
        action=p.get('action')
        items=p.get('items')
        if action not in ('replace','delete') or not isinstance(items,list) or not 1<=len(items)<=20:
            raise Stop('请选择本页待补链接的任务')
        changed=[]
        # The long SMB writer can be busy with an unrelated job. Use a short
        # isolated transaction and recheck every selected claim before commit.
        with gate,self.thunder.lock:
            db=sqlite3.connect((self.state/'tasks.db').as_uri()+'?mode=rw',uri=True,timeout=4)
            db.row_factory=sqlite3.Row
            try:
                db.execute('BEGIN IMMEDIATE')
                pending=Thunder.empty_downloads(db)
                for item in items:
                    h=item.get('h','')
                    if not re.fullmatch('[0-9a-f]{40}',h) or h in changed or h not in pending or pending[h]!=item.get('tid'):
                        raise Stop('任务状态已变化，请刷新后重新选择')
                    row=db.execute('SELECT * FROM tasks WHERE h=?',(h,)).fetchone()
                    code=row['code']
                    if item.get('code')!=code or getattr(self,'running_h',None)==h:raise Stop('请核对任务并稍后重试')
                    if any(db.execute('SELECT 1 FROM '+table+' WHERE h=?',(h,)).fetchone()
                           for table in ('qb_copies','checkpoints','partials','moves','retirement','thunder_merges','thunder_merge_pending','imports')):
                        raise Stop(code+' 有未处理的文件记录，已保留')
                    Thunder.remember_retired(db,h,'delete-bridge-record' if action=='delete' else 'replace-link')
                    for table in ('thunder_pauses','thunder_offers','thunder_yields','thunder_targets','deferred','index_wait'):
                        db.execute('DELETE FROM '+table+' WHERE h=?',(h,))
                    if action=='delete':
                        claim=db.execute('SELECT nonce,tid,ed2k FROM thunder_retired_claims WHERE h=? AND tid=? AND nonce=(SELECT nonce FROM thunder_jobs WHERE h=?)',(h,item['tid'],h)).fetchone()
                        Thunder.queue_delete(db,h,claim[0],claim[1],code,claim[2])
                        db.execute('DELETE FROM thunder_sizes WHERE h=?',(h,))
                        for table in ('thunder_jobs','thunder_source','thunder_space','replacements','clips','coexist','keep_both','events'):
                            db.execute('DELETE FROM '+table+' WHERE h=?',(h,))
                        db.execute('DELETE FROM tasks WHERE h=?',(h,))
                    else:
                        link=item.get('link','').strip()
                        try:
                            _,new,ed=self.download_link({'code':code,'ed2k':link} if link.startswith('ed2k://') else {'code':code,'magnet':link},replacement=True)
                        except (Stop,ValueError,KeyError):raise Stop(code+' 的链接格式、大小或番号不匹配')
                        if new==h:raise Stop(code+' 仍是原来的资源，请换一个链接')
                        if new in pending or db.execute('SELECT 1 FROM tasks WHERE h=? UNION ALL SELECT 1 FROM thunder_jobs WHERE h=?',(new,new)).fetchone():
                            raise Stop(code+' 的新链接已在任务列表中')
                        if self.thunder.share and os.path.lexists(self.thunder.local_root()/new):
                            raise Stop(code+' 的新链接已有下载目录，请核对')
                        Bridge.check_previous(db,code,new)
                        Bridge.remember_link(db,code,h)
                        db.execute('DELETE FROM thunder_sizes WHERE h=?',(h,))
                        if ed:db.execute("INSERT INTO thunder_sizes VALUES(?,?,'exact')",(new,int(ed.split('|')[3])))
                        # Keep the version, original timestamps, logs, scrape data
                        # and subtitle address. Reuse the cached subtitle locally.
                        sub=db.execute('SELECT url FROM ltx_subtitles WHERE h=?',(h,)).fetchone()
                        if sub:
                            name='subtitle-'+hashlib.sha256(sub[0].encode()).hexdigest()+'.srt'
                            src=self.state/h/name
                            dst=self.state/new/name
                            if src.is_file() and src.resolve()==src and 0<src.stat().st_size<=2*1024*1024:
                                dst.parent.mkdir(exist_ok=True)
                                if dst.parent.resolve()!=dst.parent:raise Stop('字幕缓存目录异常')
                                if not os.path.lexists(dst):os.link(src,dst)
                                elif dst.is_symlink() or not src.samefile(dst):raise Stop('字幕缓存冲突')
                        for table in ('task_aliases','task_origins','page_metadata','ltx_subtitles','task_times','events','replacements','clips','coexist','keep_both'):
                            db.execute('UPDATE '+table+' SET h=? WHERE h=?',(new,h))
                        db.execute('UPDATE thunder_source SET h=?,uri=? WHERE h=?',(new,ed,h))
                        db.execute("UPDATE thunder_jobs SET h=?,tid='',nonce=?,detail='' WHERE h=?",(new,secrets.token_hex(16),h))
                        db.execute('UPDATE thunder_space SET h=?,estimate=? WHERE h=?',(new,int(ed.split('|')[3]) if ed else 8*2**30,h))
                        db.execute("UPDATE tasks SET h=?,phase='queued',error='' WHERE h=?",(new,h))
                        db.execute("INSERT INTO events VALUES(NULL,?,?,?,'info','已补充下载链接，沿用原版本和刮削资料')",(new,code,int(time.time())))
                    changed.append(h)
                db.commit()
            finally:db.close()
            for h in changed:
                self.progress.pop(h,None)
                self.thunder.holds.discard(h)
                self.thunder.samples.pop(h,None)
            self.thunder.local_dirty=True
        self.wake.set()
        return dict(changed=len(changed))

    @staticmethod
    def remember_link(db,code,h):
        db.execute("""INSERT OR REPLACE INTO thunder_link_history SELECT ?,?,coalesce(
            (SELECT bytes FROM thunder_sizes WHERE h=?),
            (SELECT nullif(estimate,8589934592) FROM thunder_space WHERE h=?))""",(code,h,h,h))

    @staticmethod
    def check_previous(db,code,h):
        if db.execute("""SELECT 1 FROM thunder_deletions d JOIN thunder_jobs j USING(h,nonce,tid)
                WHERE d.h=? AND d.historical=3""",(h,)).fetchone():
            raise Stop('任务尚未完成删除，请在面板核对')
        if db.execute('SELECT 1 FROM thunder_link_history WHERE code=? AND h=?',(code,h)).fetchone():
            raise Stop('该资源之前已经换掉，请选择其他链接')
        if db.execute("SELECT 1 FROM thunder_deletions WHERE h=? AND state NOT IN ('missing','deleted')",(h,)).fetchone():
            raise Stop('旧任务尚未清理，请先核对迅雷状态')

    def manual_link(self,p):
        link=p.get('link')
        src=p.get('src')
        previous=p.get('previous')
        if not isinstance(link,str) or not 0<len(link.strip())<=8192 or len(link.strip().splitlines())!=1:
            raise Stop('请粘贴一条磁力或 ED2K 链接')
        if src not in ('JavDB','LTX') or previous not in ('JavDB','LTX'):
            raise Stop('请选择普通版或 LTX')
        link=link.strip()
        request=dict(code=p.get('code'),src=src,replace=p.get('h'),replaceTid=p.get('tid'),
                     discardOld=p.get('discardOld') is True)
        request['ed2k' if link.startswith('ed2k://') else 'magnet']=link
        c,h,ed=self.download_link(request)
        if not self.thunder.key:raise Stop('尚未配置虚拟机迅雷')
        if previous!=src and src=='JavDB' and ((self.lib/c).exists() or self.matches(c,rows=self.candidates(c).values())):
            raise Stop('已有同番号影片，不能直接换成普通版')
        return self.switch_link(request,c,h,ed,0,None,previous=previous)

    def switch_link(self,p,c,h,ed,estimate,url,*,previous=None):
        old=p['replace']
        if not isinstance(old,str) or not re.fullmatch('[a-f0-9]{40}',old) or (not url and previous is None):
            raise Stop('换链参数无效，请刷新原网页')
        if old==h:raise Stop('选择的是同一个下载资源，请选另一条链接')
        # Do not serialize a link change behind scanning, scraping or media IO.
        # Use a private writer so a rollback cannot undo the worker's updates.
        with gate,self.thunder.lock:
            if getattr(self,'running_h',None)==old:raise Stop('正在处理文件，请稍后重试')
            db=sqlite3.connect((self.state/'tasks.db').as_uri()+'?mode=rw',uri=True,timeout=3)
            db.row_factory=sqlite3.Row
            try:
                db.execute('BEGIN IMMEDIATE')
                writer=copy.copy(self)
                writer.db=db
                t=db.execute("""SELECT t.*,t.rowid AS position,j.tid,j.nonce,p.state AS parked,s.uri AS old_uri FROM tasks t
                    JOIN thunder_jobs j USING(h) JOIN thunder_space b USING(h) JOIN thunder_source s USING(h)
                    LEFT JOIN thunder_pauses p ON p.h=j.h AND p.nonce=j.nonce AND p.tid=j.tid
                    WHERE t.h=? AND t.code=? AND t.src=? AND t.phase IN ('waiting','queued')
                    AND j.files='' AND j.ready=0 AND j.pct<100 AND b.finished=0 AND s.ack=0 AND s.authorized=0
                    AND NOT EXISTS(SELECT 1 FROM thunder_yields WHERE h=t.h AND state='issued')
                    AND NOT EXISTS(SELECT 1 FROM thunder_parts WHERE h=t.h)
                    AND NOT EXISTS(SELECT 1 FROM thunder_local WHERE h=t.h)""",(old,c,previous or p['src'])).fetchone()
                if not t or t['tid']!=p.get('replaceTid'):raise Stop('任务或版本已变化，请刷新后选择同版本链接')
                if db.execute('SELECT 1 FROM tasks WHERE h=? UNION ALL SELECT 1 FROM thunder_jobs WHERE h=?',(h,h)).fetchone():
                    raise Stop('此链接已在任务列表中')
                self.check_previous(db,c,h)
                if self.thunder.share and os.path.lexists(self.thunder.local_root()/h):raise Stop('新链接已有下载目录，请核对')
                if t['parked'] not in (None,'manual','paused'):raise Stop('正在核对其他暂停操作')
                if t['error'] and old not in self.thunder.empty_downloads(db):raise Stop('请先核对下载错误和现有进度')
                if not t['tid'] and db.execute("SELECT 1 FROM thunder_offers WHERE h=? AND nonce=?",(old,t['nonce'])).fetchone():
                    raise Stop('迅雷正在创建原任务，请刷新后核对任务编号')
                if t['tid'] and p.get('discardOld') is not True:
                    raise Stop('请更新油猴脚本，确认换链清理旧下载')
                if t['tid'] and not self.thunder.switch_agent_online():
                    raise Stop('迅雷助手未上线或需要更新，原任务已保留')
                if any(db.execute('SELECT 1 FROM '+table+' WHERE h=?',(old,)).fetchone()
                       for table in ('checkpoints','partials','moves','retirement','thunder_merges','thunder_merge_pending','imports')):
                    raise Stop('已有文件处理记录，不能换链')
                changed=t['src']!=p['src']
                if changed and t['mode'] not in ('new','version'):raise Stop('此任务不支持切换版本')
                if previous is not None:
                    origin=db.execute('SELECT url FROM task_origins WHERE h=?',(old,)).fetchone()
                    url=panel.origin(origin[0]) if origin else None
                self.remember_link(db,c,old)
                # Retain the slot of an admitted task, but never steal a lent slot.
                direct=not changed and t['phase']=='waiting' and not t['error'] and not t['parked']
                phase='waiting' if direct else 'queued'
                db.execute("UPDATE tasks SET phase='cancelled',rowid=(SELECT max(rowid)+1 FROM tasks) WHERE h=?",(old,))
                db.execute('DELETE FROM thunder_pauses WHERE h=?',(old,))
                if t['tid']:
                    Thunder.queue_delete(db,old,t['nonce'],t['tid'],c,bool(t['old_uri']),historical=2)
                self.thunder.assign(h,ed,estimate,db=db)
                db.execute("INSERT INTO tasks(rowid,h,code,src,mode,phase,error) VALUES(?,?,?,?,?,?,'')",
                           (t['position'],h,c,p['src'],t['mode'],phase))
                if p.get('catalogCode'):db.execute("INSERT INTO task_aliases VALUES(?,?)",(h,p['catalogCode']))
                if url:db.execute("INSERT INTO task_origins VALUES(?,?)",(h,url))
                # Recompute library ownership, clip migration and 4K coexistence for the new version.
                for table in (() if changed else ('replacements','clips','coexist','keep_both','thunder_targets')):
                    db.execute('UPDATE '+table+' SET h=? WHERE h=?',(h,old))
                writer.store_page(h,c,writer.load_page(old,c))
                writer.store_page(h,c,p.get('page'))
                db.execute('INSERT INTO ltx_subtitles SELECT ?,url FROM ltx_subtitles WHERE h=?',(h,old))
                if ltx_subtitle(p.get('subtitle'),c):
                    db.execute('INSERT OR REPLACE INTO ltx_subtitles VALUES(?,?)',(h,p['subtitle']))
                text='已换链接，后台清理旧迅雷下载' if t['tid'] else '未接单，已直接换链接'
                note='已换链接，沿用原版本和刮削资料'
                if changed:note='已切换为'+(' LTX' if p['src']=='LTX' else '普通版')+'，保留刮削资料和字幕，重新核对入库策略'
                for key,msg in [(old,text),(h,note)]:
                    db.execute("INSERT INTO events VALUES(NULL,?,?,?,'info',?)",(key,c,int(time.time()),msg))
                db.commit()
            finally:db.close()
            self.thunder.holds.discard(old)
            self.thunder.samples.pop(old,None)
            self.progress.pop(old,None)
            self.thunder.local_dirty=True
            self.thunder.agent_signal.set()
            self.wake.set()
            return dict(h=h,phase=phase,replaceTid='',sizeBytes=int(ed.split('|')[3]) if ed else estimate,
                        sizeKind='exact' if ed else 'page')

    def enqueue(self,p):
        c,h,ed=Bridge.download_link(p)
        mode=p.get('mode','new')
        if mode not in ('new','upgrade','version') or p['src'] not in ('LTX','JavDB'):
            raise Stop('来源或策略错误')
        if mode=='upgrade' and p['src']!='LTX': raise Stop('仅允许升级为 LTX')
        estimate=p.get('sizeBytes')
        if type(estimate)!=int or not 0<estimate<120*2**30:estimate=0
        if not self.thunder.key:raise Stop('尚未配置虚拟机迅雷')
        url=panel.origin(p.get('origin'))
        if 'replace' in p:return self.switch_link(p,c,h,ed,estimate,url)
        # Targeted, live lookup. Publishing and retirement still recheck identity.
        hits=self.matches(c,rows=self.candidates(c).values())
        with gate:
            # A retired link is not a normal cancellation. Its Thunder task may
            # already have been deleted, even when the replacement has ended.
            self.check_previous(self.db,c,h)
            old=self.db.execute('SELECT * FROM tasks WHERE h=?',(h,)).fetchone()
            if old:
                if old['code']!=c: raise Stop('相同种子已关联其他番号')
                if old['phase']!='cancelled':
                    if url and old['src']==p['src']:self.db.execute('INSERT OR IGNORE INTO task_origins VALUES(?,?)',(h,url))
                    return dict(old)
                if old['src']!=p['src']:raise Stop('已取消的任务属于另一版本，请核对下载来源')
            if self.db.execute("SELECT 1 FROM tasks WHERE code=? AND phase NOT IN ('done','cancelled','skipped')",(c,)).fetchone():
                raise Stop('同番号任务未结束，请检查任务列表')
            owned=self.lib/c
            phase='queued'
            if mode in ('new','upgrade') and hits and p['src']=='LTX':
                if env.get('LTX_REPLACE')!='yes' and self.indexed_uhd(hits):
                    mode='new'
                elif env.get('LTX_REPLACE')!='yes' and not any(x['ltx'] for x in hits):
                    phase='skipped'
                else:self.ordinary(c,hits)
                mode='new'
            elif mode=='upgrade':
                raise Stop('请先让 Emby 收录原版，再提交升级')
            elif mode=='new' and (hits or owned.exists()):
                return dict(conflict=True,hits=hits[:5],upgrade=False)
            if old:
                # A cancellation does not revoke an existing client claim. Only
                # revive it after all checks, preserving downloader, nonce and parts.
                if not self.thunder.row(h):raise Stop('旧任务未分配给迅雷，请先核对下载文件')
                self.thunder.retry(h)
                self.db.execute('DELETE FROM replacements WHERE h=?',(h,))
                self.db.execute('DELETE FROM coexist WHERE h=?',(h,))
                self.store_page(h,c,p.get('page'))
                self.db.execute("UPDATE tasks SET mode=?,phase=?,error='' WHERE h=? AND phase='cancelled'",(mode,phase,h))
            else:
                # Preserve the route and estimate for policy-skipped downloads, too.
                self.thunder.assign(h,ed,estimate)
                self.store_page(h,c,p.get('page'))
                self.db.execute("INSERT INTO tasks VALUES(?,?,?,?,?,'')",(h,c,p['src'],mode,phase))
            if p.get('catalogCode'):self.db.execute('INSERT OR REPLACE INTO task_aliases VALUES(?,?)',(h,p['catalogCode']))
            if url:self.db.execute('INSERT OR REPLACE INTO task_origins VALUES(?,?)',(h,url))
            url=p.get('subtitle')
            sub=bool(ltx_subtitle(url,c))
            if sub:self.db.execute('INSERT OR REPLACE INTO ltx_subtitles VALUES(?,?)',(h,url))
        if sub and phase=='queued':self.prefetch_subtitle(h,c,url)
        return dict(h=h,phase=phase,subtitle=True) if sub else dict(h=h,phase=phase)

    def protect_owned(self,path,code):
        movies=[x for x in path.iterdir() if x.stem==code and x.suffix.lower() in
                VIDEO]
        return len(movies)!=1 or movies[0].is_symlink() or self.protected(movies[0],{})

    def upgradable(self,path,code):
        marker=path/'.bridge'
        if path.is_symlink() or not marker.is_file() or marker.is_symlink(): return False
        return bool(self.db.execute("SELECT 1 FROM tasks WHERE code=? AND src='JavDB' AND mode IN ('new','inbox') AND phase='done' AND h=?",
                        (code,marker.read_text())).fetchone())

    def note(self,t,detail,pct=None,level='info',extra=''):
        h=t['h']
        before=self.progress.get(h,{})
        changed=before.get('detail')!=detail or before.get('level')!=level
        now=int(time.time())
        self.progress[h]=dict(detail=detail,pct=pct,extra=extra,level=level,since=now if changed else before['since'])
        if changed:
            try:
                self.db.execute('INSERT INTO events(h,code,stamp,level,detail) VALUES(?,?,?,?,?)',(h,t['code'],now,level,detail[:220]))
                self.db.execute('DELETE FROM events WHERE id<=(SELECT max(id)-2000 FROM events)')
            except sqlite3.Error:pass

    def download(self,t):
        h=t['h']
        job=self.thunder.row(h)
        if job:return self.thunder.download(t,job,Stop)
        raise Stop('旧下载任务未分配给虚拟机迅雷，保留文件，请核对后取消')

    @staticmethod
    def check_title(t,video,alias=None):
        code=code_of(t['code'])
        stem=video.stem
        # Site prefixes are not part of the six-digit calendar identifier.
        if re.fullmatch(r'\d{6}-\d{3}',code):
            ids=re.findall(r'(?<!\d)(\d{6})[-_ ](\d{3})(?!\d)',stem)
            if any('-'.join(pair)!=code for pair in ids):raise Stop('下载影片番号与任务不符，未入库，请核对')
            if ids:
                stem=re.sub(r'(?i)^(?:\d{3}_)?3xplanet_(?=1pon(?:do)?[-_ ]|\d{6}[-_ ]\d{3})','',stem)
                stem=re.sub(r'(?i)(?<![a-z0-9])(?:1pon(?:do)?|caribbean)[-_ ]+(?=\d{6}[-_ ]\d{3})','',stem)
        if kirari_code(stem)==code:
            stem=code
        if re.fullmatch(r'HEYDOUGA-\d{4}-\d{3,4}',code) and re.fullmatch(resource_pattern(code),stem,re.I):
            return code
        # The series title repeats the CWPBD serial. Only ignore that
        # adjacent title when both numbers match the requested edition.
        if re.fullmatch(r'CWPBD-\d{2,6}',code):
            serial=code.split('-')[1].lstrip('0') or '0'
            stem=re.sub(r'(?i)(?<![a-z0-9])CWPBD[-_ ]+0*'+serial+
                        r' +CATWALK +POISON +0*'+serial+r'(?![a-z0-9])',code,stem)
        # Do not treat a contradictory compact edition as a nameless file.
        for compact in re.findall(r'(?i)(?<![a-z0-9])\d{0,4}[a-z]{2,12}\d{5}hhb(?![a-z0-9])',stem):
            if not re.fullmatch(resource_pattern(code,alias),compact,re.I):
                raise Stop('下载影片番号与任务不符，未入库，请核对')
        actual=filename_code(stem)
        # No name hint is common; contradictory identifiers must not be treated as no hint.
        tokens=re.findall(r'(?i)(?<![a-z0-9])(?:fc2[-_ ]*(?:ppv[-_ ]*)?\d{5,9}|\d{0,4}[a-z]{2,12}[-_ ]+\d{2,9})(?![a-z0-9])',stem)
        if split_hint(stem):
            raise Stop('疑似分卷正片，禁止只入库最大文件，已保留全部下载')
        # JavDB lists 300MIUM titles as MIUM. Preserve other numeric studios.
        allowed={code}
        if re.fullmatch(r'MIUM-\d{2,9}',code):allowed.add('300'+code)
        pattern=resource_pattern(code,alias)
        def mismatch(value):
            return value and value not in allowed and not re.fullmatch(pattern,value,re.I)
        # A compound identifier can be truncated by filename_code (e.g. HEYDOUGA-4030-865).
        if code.count('-')>1 and re.search(r'(?i)(?<![a-z0-9])'+pattern+r'(?![a-z0-9])',video.stem):
            allowed.add('-'.join(code.split('-')[:2]))
        if mismatch(actual) or any(mismatch(filename_code(token)) for token in tokens):
            raise Stop('下载影片番号与任务不符，未入库，请核对')
        return actual

    def download_inventory(self,t,folder,video,files):
        code=code_of(t['code'])
        stem=code+('-LTX' if t['src']=='LTX' else '')
        alias=self.db.execute('SELECT alias FROM task_aliases WHERE h=?',(t['h'],)).fetchone() if 'h' in t.keys() and hasattr(self,'db') else None
        self.check_title(t,video,alias[0] if alias else None)
        names=[video.name]
        entries={}
        extras=False
        for item in files:
            rel=Path(item['name'])
            source=folder/rel
            if (rel.is_absolute() or '..' in rel.parts or source.resolve()!=source or
                    not source.is_relative_to(folder) or str(rel) in entries):
                raise Stop('下载清单路径异常')
            if source!=video and (rel.suffix.lower() not in SUBS or source.parent!=video.parent):
                # Even skipped files are not covered by the video receipt.
                extras=True
                continue
            if (not source.is_file() or item['progress']<1 or not item['size'] or
                    source.stat().st_size!=item['size']):raise Stop('下载附件缺失或未完成')
            if source!=video:names.append(source.name)
            entries[str(rel)]=self.identity(source)
        subs=dict(self.subtitle_map(names,stem))
        return dict(h=t['h'],video=str(video),entries=entries,subs=subs,extras=extras)

    def check_download(self,t,dest,cleanup=False):
        bundle=self.download_bundle
        if bundle['h']!=t['h']:raise Stop('下载清单不匹配')
        folder=self.thunder.folder(t['h'])
        raw=json.dumps(bundle,sort_keys=True)
        if cleanup:
            receipt=self.db.execute('SELECT files FROM qb_manifest WHERE h=?',(t['h'],)).fetchone()
            if not receipt or receipt[0]!=raw:raise Stop('下载清单变化，保留整个下载任务')
            if bundle['extras']:raise Stop('包含未迁移附件，保留整个下载任务，请人工处理')
            # Cleanup can remove a containing folder: account for unlisted files, too.
            seen=set()
            def fail(exc):raise exc
            for root,dirs,files in os.walk(folder,onerror=fail):
                if any((Path(root)/n).is_symlink() for n in dirs):raise Stop('下载目录有链接，不清理')
                seen.update(str((Path(root)/n).relative_to(folder)) for n in files)
            if seen!=set(bundle['entries']):raise Stop('下载目录有未登记文件，不清理')
        for name,sig in bundle['entries'].items():
            src=folder/name
            if src.resolve()!=src or self.identity(src)!=sig:raise Stop('下载内容变化，保留下载副本')
        for out,name in bundle['subs'].items():
            sub=dest/out
            if sub.is_symlink() or not sub.is_file() or self.file_hash(sub)!=self.file_hash(Path(bundle['video']).parent/name):
                raise Stop('下载字幕校验失败，保留下载副本')
        if not cleanup:self.db.execute('INSERT OR REPLACE INTO qb_manifest VALUES(?,?)',(t['h'],raw))

    @staticmethod
    def check_login(header):
        try:
            with requests.Session() as session:
                session.trust_env=False
                res=session.get('https://javdb.com/',headers={'Cookie':header},
                                timeout=(3,6),allow_redirects=False)
            if res.status_code!=200:
                return 'unknown',f'站点返回 HTTP {res.status_code}，暂时无法确认登录'
            if re.search(r'(?i)href\s*=\s*["\x27](?:https://javdb\.com)?/(?:logout|sign_out|users/sign_out)(?:[?/"\x27]|$)',res.text):
                return 'valid','已登录，Cookie 有效'
            if re.search(r'(?i)href\s*=\s*["\x27](?:https://javdb\.com)?/(?:login|users/sign_in)(?:[?/"\x27]|$)',res.text):
                return 'invalid','未登录，Cookie 可能已过期或不完整'
            return 'unknown','未识别到登录标记，可能是验证页'
        except requests.RequestException:
            return 'unknown','访问超时或网络异常，暂时无法确认登录'

    def check_cookie(self,value,manual=False):
        if value=='':return dict(status='empty',message='未设置，使用公开页面')
        try:header=panel.cookie_header(value)
        except ValueError as exc:return dict(status='format',message=str(exc))
        key=hashlib.sha256(header.encode()).digest()
        def worker():
            try:status,msg=self.check_login(header)
            except Exception:status,msg='unknown','暂时无法确认登录'
            now=int(time.time())
            result=dict(status=status,message='格式正确 · '+msg,checked=now)
            with self.cookie_lock:
                self.cookie_result=(key,result)
                if value==env.get('JAVDB_COOKIE'):
                    self.session_state=result['message']
                    self.last_check=now
        with self.cookie_lock:
            if self.cookie_result:
                k,answer=self.cookie_result
                if answer['status']=='pending':
                    return answer if k==key else dict(status='busy',message='正在完成上一次检测')
                if not manual and k==key and time.time()-answer['checked']<90:
                    if value==env.get('JAVDB_COOKIE'):
                        self.session_state=answer['message']
                        self.last_check=answer['checked']
                    return answer
            result=dict(status='pending',message='格式正确 · 正在核对 JavDB 登录状态…')
            self.cookie_result=(key,result)
            Thread(target=worker,daemon=True).start()
            return result

    def probe(self):
        result=self.check_cookie(env.get('JAVDB_COOKIE',''))
        self.next_probe=time.time()+(2 if result['status'] in ('busy','pending') else int(env.get('PROBE_HOURS','6'))*3600)
        if result['status'] in ('empty','format'):
            self.session_state=result['message']
            self.last_check=int(time.time())

    def prune_cache(self):
        self.next_prune=time.time()+3600
        root=self.state/'metadata'
        if not root.is_dir() or root.is_symlink():return
        days=int(env.get('CACHE_DAYS','30'))
        entries=sorted((d for d in root.iterdir() if d.is_dir() and not d.is_symlink() and
                       re.fullmatch('[0-9a-f]{64}',d.name)),key=lambda x:x.stat().st_mtime,reverse=True)
        for i,d in enumerate(entries):
            if not days or i>=256 or d.stat().st_mtime<time.time()-days*86400:
                shutil.rmtree(d,ignore_errors=True)

    def reuse(self,t):
        dest=self.target(t)
        nfo=dest/'movie.nfo'
        if not nfo.is_file():
            files=list(dest.glob('*.nfo'))
            if len(files)!=1:return None
            nfo=files[0]
        if nfo.is_symlink() or nfo.stat().st_size>8*1024**2:return None
        try:
            root=ElementTree.parse(nfo).getroot()
            code=t['code']
            pattern=r'(?i)(?<![a-z0-9])'+code.replace('-',r'[-_ ]?')+r'(?![a-z0-9])'
            if not root.findtext('title') or not any(re.search(pattern,root.findtext(k) or '') for k in ('id','title','originaltitle','sorttitle')):return None
            if any((x.text or '').strip().upper()=='LTX' for x in root.findall('tag')):raise Stop('原有元数据标记为 LTX，停止覆盖')
            if not all((dest/name).is_file() and not (dest/name).is_symlink() for name in ART[1:]):return None
            from PIL import Image
            from scrape_cli import badge
            out=self.state/t['h']
            out.mkdir(exist_ok=True)
            if out.is_symlink():raise Stop('缓存目录异常')
            shutil.copyfile(nfo,out/'movie.nfo')
            for name in ART[1:]:
                with Image.open(dest/name) as im:
                    if name=='fanart.jpg':
                        im.verify()
                        shutil.copyfile(dest/name,out/name)
                    else:badge(im.convert('RGB'),force=True).save(out/name,'JPEG',quality=96,subsampling=0)
            self.note(t,'复用原有 NFO 和封面，仅添加 LTX 角标')
            return out
        except (OSError,ValueError,ElementTree.ParseError):
            return None

    @staticmethod
    def checked_clips(state):
        if (not isinstance(state,dict) or not isinstance(state.get('Segments'),list)
            or not isinstance(state.get('Revision'),str) or not state['Revision'].strip()):
            raise Stop('片段快照或修订号异常')
        ids=set()
        for rec in state['Segments']:
            if (not isinstance(rec,dict) or not isinstance(rec.get('Id'),str) or not rec['Id'].strip()
                or rec['Id'] in ids or any(type(rec.get(k)) is not int for k in ('StartMs','EndMs','Order'))
                or not 0<=rec['StartMs']<rec['EndMs'] or rec['Order']<0):
                raise Stop('片段记录异常')
            ids.add(rec['Id'])
        return state['Segments']

    def save_clips(self,t,plan):
        if not plan:return
        old=str(json.loads(plan['signature'])[0])
        if not old.isdecimal():raise Stop('原影片 ID 异常')
        try:
            state=self.emby('SegmentLoop/State/'+old).json()
        except Stop as exc:
            if str(exc)!='接口 HTTP 404':raise
            raise Stop('无法确认原版片段（SegmentLoop 404），未覆盖，请检查插件和影片 ID') from exc
        records=self.checked_clips(state)
        self.db.execute('INSERT OR REPLACE INTO clips VALUES(?,?,?)',(t['h'],old,json.dumps(records)))
        self.note(t,'已保存原版片段：'+str(len(records))+' 个')

    def restore_clips(self,t,new):
        row=self.db.execute('SELECT records FROM clips WHERE h=?',(t['h'],)).fetchone()
        if not row:raise Stop('缺少原版片段快照，拒绝清理原版')
        records=json.loads(row[0])
        if not records:return
        if not new.isdecimal():raise Stop('新版影片 ID 异常')
        self.note(t,'同步 SegmentLoop 片段到新版')
        state=self.emby('SegmentLoop/State/'+new).json()
        target=self.checked_clips(state)
        # SegmentLoop allows copies with distinct IDs at the same time range.
        # Only unrelated target edits conflict, not our own records on a retry.
        self.checked_clips(dict(Revision='stored',Segments=records))
        source={x['Id']:x for x in records}
        existing={x['Id']:x for x in target}
        occupied={(x['StartMs'],x['EndMs']) for x in target if source.get(x['Id'])!=x}
        pending=[x for x in records if existing.get(x['Id'])!=x]
        if any(x['Id'] in existing or (x['StartMs'],x['EndMs']) in occupied for x in pending):
            raise Stop('新版片段有冲突，已保留两版，请核对')
        merged=target+pending
        if pending:
            info=self.emby('Items',params=dict(Ids=new,StartIndex=0,Limit=1)).json()['Items']
            if len(info)!=1 or str(info[0]['Id'])!=new or max(x['EndMs'] for x in pending)*10000>int(info[0].get('RunTimeTicks') or 0):
                raise Stop('新版时长未确认或片段越界，暂留旧版')
            self.emby('SegmentLoop/Segments/'+new,data=json.dumps(dict(ItemId=new,Segments=merged,
                ExpectedRevision=state['Revision'])),headers={'Content-Type':'application/json'})
            actual=self.checked_clips(self.emby('SegmentLoop/State/'+new).json())
            if not all(x in actual for x in merged):raise Stop('片段回读不一致，暂留旧版')
        self.note(t,'已核对新版片段：'+str(len(records))+' 个')

    def artwork_due(self):
        return self.db.execute("""SELECT t.*,a.tries FROM pending_artwork a JOIN tasks t USING(h)
            WHERE a.due<=? AND t.phase='done' AND t.mode='new' ORDER BY a.due LIMIT 1""",
            (int(time.time()),)).fetchone()

    def start_artwork(self):
        # Called by run() with apply_lock. At most one fetch, independent of
        # the media writer and the scheduler's shared Emby session.
        if self.art_worker and self.art_worker.is_alive():return
        if self.artwork_due() and not self.thunder.transfer_active():
            self.art_worker=Thread(target=self.retry_artwork,daemon=True)
            self.art_worker.start()

    def artwork_owned(self,t,dest):
        h=t['h']
        row=self.db.execute("""SELECT 1 FROM tasks t JOIN pending_artwork a USING(h)
            WHERE t.h=? AND t.phase='done' AND t.mode='new' AND t.code=? AND t.src=? AND a.tries=?
            AND NOT EXISTS(SELECT 1 FROM replacements r JOIN tasks u ON r.h=u.h
                WHERE r.path=? AND r.h<>t.h AND u.phase NOT IN ('done','cancelled','skipped'))""",
            (h,t['code'],t['src'],t['tries']+1,str(dest))).fetchone()
        marker=dest/'.bridge'
        return (row and self.target(t)==dest and dest.resolve()==dest and not marker.is_symlink()
                and marker.is_file() and marker.read_text()==h and self.valid_text(t,dest))

    @staticmethod
    def missing_artwork(dest):
        missing=[]
        for name in ART[1:]:
            path=dest/name
            if not os.path.lexists(path):missing.append(name)
            elif path.is_symlink() or not path.is_file() or not path.stat().st_size:
                raise Stop('现有图片为空或路径异常，保留原件')
        return missing

    def install_artwork(self,t,dest,tmp):
        with self.thunder.library_write():
            fd=os.open(dest,os.O_DIRECTORY|os.O_NOFOLLOW)
            try:
                for name in self.missing_artwork(dest):
                    src=Path(tmp)/name
                    if src.is_symlink() or not src.is_file() or not src.stat().st_size:raise Stop('图片不完整')
                    part='.art-'+secrets.token_hex(12)
                    with src.open('rb') as a:
                        out=os.open(part,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o644,dir_fd=fd)
                        try:
                            with os.fdopen(out,'wb') as b:
                                shutil.copyfileobj(a,b)
                                b.flush()
                                os.fsync(b.fileno())
                            if not self.artwork_owned(t,dest) or not os.path.samestat(os.fstat(fd),dest.stat()):
                                raise Stop('补图目录变化')
                            exchange(part,name,1,dir_fd=fd)
                        except BaseException:
                            os.unlink(part,dir_fd=fd)
                            raise
                os.fsync(fd)
            finally:os.close(fd)

    def retry_artwork(self):
        t=None
        try:
            with self.apply_lock:
                t=self.artwork_due()
                if not t or self.thunder.transfer_active():return
                h=t['h']
                self.db.execute('UPDATE pending_artwork SET tries=tries+1,due=? WHERE h=?',
                    (int(time.time())+min(86400,1800*2**min(t['tries'],6)),h))
                dest=self.target(t)
                if not self.artwork_owned(t,dest):return
                missing=self.missing_artwork(dest)
                page=self.load_page(h,t['code'])
                scratch,revision=self.tmp,self.revision
                child={k:env[k] for k in ('PATH','LANG','VIRTUAL_ENV') if k in env}
                child.update(BRIDGE_BADGE=t['src'],PYTHONPATH=str(HOME/'.upstream')+os.pathsep+env.get('PYTHONPATH',''))
            if missing:
                with tempfile.TemporaryDirectory(dir=scratch) as tmp:
                    child.update(TMPDIR=tmp,HOME=tmp)
                    proc=subprocess.run([sys.executable,str(HOME/'bridge.py'),'--render-page'],
                        input=json.dumps([t['code'],page]).encode(),cwd=tmp,env=child,timeout=22,
                        stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                    if proc.returncode:raise Stop('封面仍不可用')
                    with self.apply_lock:
                        if revision!=self.revision or not self.artwork_owned(t,dest):return
                        self.install_artwork(t,dest,tmp)
            with self.reader() as (client,config):
                with self.apply_lock:
                    if revision!=self.revision or not self.artwork_owned(t,dest) or self.missing_artwork(dest):return
                client.emby('Library/Media/Updated',data=json.dumps({'Updates':[{
                    'Path':config['EMBY_LIBRARY'].rstrip('/')+'/'+dest.name,'UpdateType':'Modified'}]}),
                    headers={'Content-Type':'application/json'})
            with self.apply_lock:
                if revision!=self.revision or not self.artwork_owned(t,dest) or self.missing_artwork(dest):return
                self.db.execute('DELETE FROM pending_artwork WHERE h=?',(h,))
                self.note(t,'封面补齐，已通知 Emby')
        except (OSError,Stop,WriterBusy,subprocess.TimeoutExpired,requests.RequestException,sqlite3.Error,ValueError) as exc:
            with self.apply_lock:
                if t and self.pending_art(t):
                    if isinstance(exc,WriterBusy):
                        self.db.execute('UPDATE pending_artwork SET due=?,tries=? WHERE h=? AND tries=?',
                            (int(time.time())+60,t['tries'],h,t['tries']+1))
                    reason=str(exc) if isinstance(exc,Stop) else type(exc).__name__
                    self.note(t,'补图暂未完成，稍后自动重试 · '+reason,level='warn')

    def pending_art(self,t):
        return 'mode' in t.keys() and t['mode']=='new' and self.db.execute('SELECT 1 FROM pending_artwork WHERE h=?',(t['h'],)).fetchone()

    @staticmethod
    def valid_text(t,folder):
        try:
            path=folder/'movie.nfo'
            if path.resolve()!=path or not path.is_file():return False
            tree=ElementTree.parse(path)
            return tree.findtext('id')==t['code'] and bool((tree.findtext('title') or '').strip())
        except (OSError,ElementTree.ParseError):return False

    def scrape(self,t):
        d=self.state/t['h']
        d.mkdir(exist_ok=True)
        code=code_of(t['code'])
        root=self.state/'metadata'
        cache=root/hashlib.sha256((code+':'+t['src']).encode()).hexdigest()
        days=int(env.get('CACHE_DAYS','30'))
        def valid(path):
            try:
                return (not path.is_symlink() and all((path/n).is_file() and (path/n).stat().st_size for n in ART)
                        and ElementTree.parse(path/'movie.nfo').findtext('id','').upper()==code)
            except (OSError,ElementTree.ParseError):return False
        if self.pending_art(t) and self.valid_text(t,d):return d
        if (d/'ready').is_file() and (d/'ready').read_bytes()==t['src'].encode() and valid(d):
            self.note(t,'复用已完成的刮削结果')
            return d
        page=self.load_page(t['h'],code)
        fields,covers=page_fields(page)
        if days and valid(cache) and cache.stat().st_mtime>=time.time()-days*86400:
            self.note(t,'命中元数据缓存')
            self.cache_hits+=1
            self.last_scrape=code+' · 复用缓存'
            if fields:
                for name in ART:shutil.copyfile(cache/name,d/name)
                overlay_page(d/'movie.nfo',code,fields)
                (d/'ready').write_bytes(t['src'].encode())
                return d
            return cache
        cfg=d/'empty.toml'
        cfg.write_text('')
        child={k:env[k] for k in ('PATH','LANG','VIRTUAL_ENV') if k in env}
        child.update(TMPDIR=str(self.tmp),HOME=str(d),BRIDGE_BADGE=t['src'],
                     PYTHONPATH=str(HOME/'.upstream')+os.pathsep+env.get('PYTHONPATH',''))
        rendered=private=False
        if fields.get('title') and (fields.get('actors') or fields.get('date')) and covers:
            sources=[]
            for key,label in (('title','标题'),('actors','演员'),('date','日期')):
                if key in fields:sources.append(label+'来自'+(' LTX' if key in page.get('ltx',{}) else ' JavDB'))
            self.note(t,'使用网页资料，'+'、'.join(sources)+'，正在获取封面')
            cover_detail=''
            text_ok='mode' in t.keys() and t['mode']=='new' and not self.replacement(t['h'])
            if text_ok:child['BRIDGE_TEXT_FALLBACK']='yes'
            try:
                proc=subprocess.run([sys.executable,str(HOME/'bridge.py'),'--render-page'],
                    input=json.dumps([code,page]).encode(),cwd=d,env=child,timeout=22,
                    stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
                rendered=proc.returncode==0 and valid(d)
                if text_ok and proc.returncode==3 and self.valid_text(t,d):
                    self.db.execute('INSERT OR IGNORE INTO pending_artwork VALUES(?,?,0)',(t['h'],int(time.time())+900))
                    self.note(t,'网页资料已生成，封面暂不可用，入库后后台补图',level='warn')
                    return d
                if rendered:self.db.execute('DELETE FROM pending_artwork WHERE h=?',(t['h'],))
                attempts=[line[6:] for line in (proc.stdout or b'').splitlines()
                          if line in (b'cover:LTX',b'cover:JavDB')]
                if attempts:
                    cover_detail='，封面请求 '+str(len(attempts))+' 次（'+' → '.join(a.decode() for a in attempts)+'）'
            except subprocess.TimeoutExpired:pass
            if not rendered:self.note(t,'网页资料处理未完成'+cover_detail+'，改用原有刮削流程补齐')
        elif page:self.note(t,'网页资料不完整，继续刮削补齐')
        for private in (() if rendered else (False,True)):
            if private:
                if not env.get('JAVDB_COOKIE'):raise Deferred('需要登录或页面不可用')
                try:child['JAVDB_COOKIE']=panel.cookie_header(env['JAVDB_COOKIE'])
                except ValueError as exc:raise Deferred(str(exc)) from exc
            self.note(t,'刮削 JavDB 元数据和封面（登录）' if private else '刮削 JavDB 元数据和封面（公开页面）')
            try:
                proc=subprocess.run([sys.executable,str(HOME/'scrape_cli.py'),code,'--config',str(cfg),
                    '--flat','--overwrite','--timeout','15','--retries','0','-o',str(d)],cwd=d,
                    timeout=70,env=child,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
            except subprocess.TimeoutExpired:raise Deferred('刮削超时')
            if not proc.returncode:break
            reason=(proc.stderr or b'').decode('utf8','replace')
            if 'HTTP 429' in reason:raise Deferred('站点限流')
            if any(x in reason for x in ('HTTP 50','timed out','ConnectionError','Failed to establish','NameResolutionError')):
                raise Deferred('网络或站点暂时不可用')
            if '番号不匹配' in reason:raise Stop('元数据番号不符')
            if private:
                if '没有找到精确匹配' in reason:raise Deferred('JavDB 搜索未匹配到番号，请核对搜索结果或页面结构')
                if 'HTTP 403' in reason or 'HTTP 401' in reason:raise Deferred('JavDB 或图片服务拒绝访问，请检查登录和访问权限')
                if '封面' in reason or 'image' in reason.lower():raise Deferred('封面获取或处理失败')
                raise Deferred('刮削器执行失败，未确认是登录问题')
        if not valid(d):raise Stop('刮削结果不完整或番号不符')
        if not rendered and fields:overlay_page(d/'movie.nfo',code,fields)
        (d/'ready').write_bytes(t['src'].encode())
        if rendered:
            self.last_scrape=code+' · 使用网页资料'
            self.note(t,'已使用随任务发送的网页资料'+cover_detail+'，跳过在线搜索和详情页')
        else:self.last_scrape=code+(' · 登录后成功' if private else ' · 公开页面成功')
        if days:
            try:
                root.mkdir(exist_ok=True,mode=0o700)
                cache.mkdir(exist_ok=True)
                if not cache.is_symlink():
                    for name in ART:shutil.copyfile(d/name,cache/name)
                    os.utime(cache,None)
            except OSError:
                if cache.is_dir() and not cache.is_symlink():shutil.rmtree(cache,ignore_errors=True)
        return d

    def recheck(self,h=None,as_ltx=False):
        count=0
        with gate:
            query="SELECT * FROM tasks WHERE phase='skipped' AND "+("(src='LTX' OR mode='inbox')" if h is None and as_ltx else "src='LTX'" if h is None else "h=?")
            for row in self.db.execute(query,() if h is None else (h,)).fetchall():
                if row['mode']=='inbox':
                    try:self.local_file(row)
                    except (Stop,OSError):
                        if h is not None:raise Stop('源文件已变化，请重新扫描')
                        continue
                    normal=self.normal_inbox(row['h'])
                    if normal and (as_ltx or h is None):continue
                    if normal:
                        if self.replacement(row['h']):raise Stop('旧任务有覆盖记录，请移出后重新导入')
                        self.db.execute("UPDATE tasks SET src='JavDB' WHERE h=?",(row['h'],))
                        self.db.execute('DELETE FROM coexist WHERE h=?',(row['h'],))
                if self.db.execute("SELECT 1 FROM tasks WHERE code=? AND phase NOT IN ('done','cancelled','skipped') AND NOT (mode='new' AND phase='waiting' AND error='下载任务已被移除')",(row['code'],)).fetchone():continue
                if as_ltx and row['mode']=='inbox':
                    self.db.execute("UPDATE tasks SET src='LTX' WHERE h=? AND phase='skipped'",(row['h'],))
                self.note(row,'按 LTX 重新排队' if as_ltx else '重新检查，等待调度')
                count+=self.db.execute("UPDATE tasks SET phase=CASE WHEN mode='inbox' THEN 'local' ELSE 'queued' END,error='' WHERE h=? AND phase='skipped'",(row['h'],)).rowcount
        self.catalog_until=0
        return count

    @staticmethod
    def subtitle_map(entries,stem):
        videos=[Path(n) for n in entries if Path(n).suffix.lower() in VIDEO]
        if len(videos)!=1:raise Stop('原版主文件不唯一')
        old=videos[0].stem
        names={}
        pairs={n.casefold() for n in entries}
        prefix=r'(?i)^'+r'[\s._\-\[\]【】]+'.join(map(re.escape,re.findall(r'[^\s._\-\[\]【】]+',old)))+r'(?=[\s._\-\[\]【】]|$)'
        for n in entries:
            ext=Path(n).suffix.lower()
            if ext not in ('.srt','.ass','.ssa','.vtt','.sub','.idx'):continue
            if ext=='.idx' and (n[:-4]+'.sub').casefold() not in pairs:raise Stop('IDX 缺少配对 SUB，保留原版')
            if ext=='.sub' and (n[:-4]+'.idx').casefold() not in pairs:raise Stop('SUB 未配对，保留原版待人工核对')
            base=Path(n).stem
            tail=re.sub(prefix,'',base)
            if tail==base and (filename_code(base.split('.')[0]) or
                    re.search(r'(?i)(?<![a-z0-9])(?:\d{0,4}[a-z]{2,12}|fc2)[\s_.-]*\d{2,9}(?!\d)',base)):
                raise Stop('字幕番号或归属不明，保留原版')
            tail=re.sub(r'[\s_\[\]【】]+','.',tail).strip('.-')
            lang={'简体':'zh-Hans','简中':'zh-Hans','chs':'zh-Hans','繁体':'zh-Hant','繁中':'zh-Hant','cht':'zh-Hant'}
            suffix=''.join('.'+lang.get(x.lower(),x) for x in tail.split('.') if x)+ext
            name=stem+suffix
            if name.casefold() in names or len(os.fsencode(name))>255:
                raise Stop('字幕重名或文件名过长，保留原版')
            names[name.casefold()]=(name,n)
        return list(names.values())

    @staticmethod
    def file_hash(path):
        h=hashlib.sha256()
        with path.open('rb') as f:
            while data:=f.read(1024**2):h.update(data)
        return h.digest()

    def inbox_subtitles(self,video,names,stem):
        # A watch directory can contain unrelated titles. Only pick exact
        # sidecars (Movie.srt, Movie.zh.srt) with one possible owner.
        base=video.stem.casefold()
        def belongs(name,parent):return name==parent or name.startswith(parent+'.')
        subs=[n for n in names if Path(n).suffix.lower() in SUBS and belongs(Path(n).stem.casefold(),base)]
        if not subs:return {}
        owners=[Path(n).stem.casefold() for n in names if n!=video.name and Path(n).suffix.lower() in VIDEO]
        if any(belongs(Path(n).stem.casefold(),owner) for n in subs for owner in owners):
            raise Stop('同名字幕可能对应多部影片，保留源文件待核对')
        result={}
        for name,original in self.subtitle_map([video.name,*subs],stem):
            path=video.parent/original
            if path.is_symlink() or not path.is_file() or not path.stat().st_size:
                raise Stop('导入字幕为空或路径异常，保留源文件')
            result[name]=(path,self.identity(path))
        return result

    def track_old(self,t,dest,newfile):
        entries={}
        for x in dest.iterdir():
            if x.is_symlink() or not x.is_file() or (x.name!='.bridge' and x.suffix.lower() not in
                VIDEO+('.jpg','.jpeg','.png','.webp','.nfo','.srt','.ass','.ssa','.vtt','.sub','.idx')):
                raise Stop('旧目录有未知文件，停止覆盖')
            entries[x.name]=self.identity(x)
        movies=[x for x in dest.iterdir() if x.suffix.lower() in VIDEO]
        if len(movies)!=1 or (t['mode']=='upgrade' and movies[0].stem!=t['code']):raise Stop('原视频不唯一或已变化')
        plan=self.replacement(t['h'])
        if not plan:raise Stop('缺少覆盖授权')
        _,directory,approved=json.loads(plan['signature'])
        if (dest.is_symlink() or self.identity(dest)!=directory or entries!=dict(approved)
                or dest!=Path(plan['path'])):
            raise Stop('原版在读取片段时发生变化，停止覆盖')
        # Never authorize deletion from a second enumeration of the live directory.
        data=[directory.split(':')[:2],dict(approved),newfile.name,self.identity(newfile)]
        self.db.execute('INSERT OR REPLACE INTO retirement VALUES(?,?)',(t['h'],json.dumps(data)))

    def retire(self,t,dest):
        h=t['h']
        row=self.db.execute('SELECT manifest FROM retirement WHERE h=?',(h,)).fetchone()
        if not row or t['src']!='LTX' or not re.fullmatch('[0-9a-f]{40}|[0-9a-f]{64}',h):raise Stop('原版清单异常，不自动删除')
        inode,entries,name,signature=json.loads(row[0])
        new=dest/name
        if dest.is_symlink() or new.is_symlink() or self.identity(new)!=signature:
            raise Stop('LTX 文件发生变化，不删除旧片')
        old=(dest.parent.parent if self.replacement(h) else dest.parent)/('.bridge-backup-'+h)
        plan=self.replacement(h)
        if not plan or not self.db.execute('SELECT 1 FROM clips WHERE h=?',(h,)).fetchone():
            raise Stop('缺少片段或原版清单，停止清理')
        _,approved_dir,approved_files=json.loads(plan['signature'])
        if entries!=dict(approved_files) or inode!=approved_dir.split(':')[:2]:
            raise Stop('原版清单与首次授权不一致')
        claims=dict(self.db.execute('SELECT name,claim FROM retired_files WHERE h=?',(h,)))
        if old.is_symlink():raise Stop('原版路径异常')
        if not old.exists():
            if set(claims)!=set(entries):raise Stop('旧版备份目录意外消失，请核对')
            return
        self.check_backup(old,inode,entries,claims)
        for target,original in self.subtitle_map(entries,new.stem):
            sub=dest/target
            prior=old/claims.get(original,original)
            if not prior.exists():prior=old/original
            if sub.is_symlink() or not sub.is_file() or (prior.exists() and self.file_hash(prior)!=self.file_hash(sub)):
                raise Stop('字幕未完整迁移，保留原版')
        # Claim one entry at a time; a crash after rename or unlink is resumable.
        # Keep the original video to the end, never delete a replacement at its old name.
        for filename in sorted(entries,key=lambda s:Path(s).suffix.lower() in VIDEO):
            if self.identity(new)!=signature:raise Stop('新版已变化，停止清理')
            src=old/filename
            if filename not in claims:
                claims[filename]='.retiring-'+secrets.token_hex(12)
                self.db.execute('INSERT INTO retired_files VALUES(?,?,?)',(h,filename,claims[filename]))
            claimed=old/claims[filename]
            if os.path.lexists(src):
                if src.is_symlink() or self.identity(src)!=entries[filename]:raise Stop('旧文件已变化')
                exchange(src,claimed,1)
                syncdir(old)
            if os.path.lexists(claimed):
                if claimed.is_symlink() or self.identity(claimed).rsplit(':',1)[0]!=entries[filename].rsplit(':',1)[0]:
                    raise Stop('清理时文件身份变化，保留隔离文件')
                claimed.unlink()
        old.rmdir()
        syncdir(old.parent)

    def check_backup(self,folder,inode,entries,claims):
        if folder.is_symlink() or self.identity(folder).split(':')[:2]!=inode:raise Stop('原版目录已变化')
        actual={x.name for x in folder.iterdir()}
        for n,signature in entries.items():
            key=n if n in actual else claims.get(n)
            if not key:raise Stop('原版文件缺失，拒绝清理')
            if key not in actual:continue
            actual.remove(key)
            path=folder/key
            if path.is_symlink() or not path.is_file():raise Stop('原版文件类型变化')
            observed=self.identity(path)
            if key!=n:signature,observed=(s.rsplit(':',1)[0] for s in (signature,observed))
            if signature!=observed:raise Stop('原版目录内容变化，停止清理')
        if actual:raise Stop('原版目录内容变化，停止清理')

    def recover_move(self,t):
        row=self.db.execute('SELECT m.stage,i.path,i.identity FROM moves m JOIN imports i USING(h) WHERE h=?',(t['h'],)).fetchone()
        if not row:return
        stage=Path(row['stage'])
        source=Path(row['path'])
        if not os.path.lexists(stage):return
        if (stage.is_symlink() or stage.parent.is_symlink() or not stage.is_file()
            or stage.parent.name not in ('.bridge-backup-'+t['h'],'.bridge-new-'+t['h'])
            or self.inbox_root(source) is None or source.parent.resolve()!=source.parent
            or self.identity(stage).rsplit(':',1)[0]!=row['identity'].rsplit(':',1)[0]):
            raise Stop('同盘移动中断，暂存文件异常，需人工核对')
        if os.path.lexists(source):raise Stop('源路径已被占用，保留移动暂存文件，请核对')
        exchange(stage,source,1)
        self.db.execute('UPDATE moves SET restored=? WHERE h=?',(self.identity(source),t['h']))
        syncdir(source.parent)
        syncdir(stage.parent)
        self.note(t,'已将未发布的视频移回导入目录')

    def try_move(self,t,video,out,original):
        if video.stat().st_dev!=out.parent.stat().st_dev:return False
        if self.identity(video)!=original:raise Stop('移动前源文件已变化')
        self.db.execute('INSERT OR REPLACE INTO moves VALUES(?,?,?)',(t['h'],str(out),original))
        try:exchange(video,out,1)
        except OSError as exc:
            if exc.errno!=errno.EXDEV:raise
            self.db.execute('DELETE FROM moves WHERE h=?',(t['h'],))
            return False
        moved=self.identity(out)
        if out.is_symlink() or moved.rsplit(':',1)[0]!=original.rsplit(':',1)[0]:
            raise Stop('移动时源文件已变化，请核对暂存目录')
        self.db.execute('INSERT OR REPLACE INTO inbox_copies VALUES(?,?,?)',(t['h'],out.name,moved))
        syncdir(video.parent)
        self.note(t,'同盘移动完成，未复制视频数据',100)
        return True

    def save_checkpoint(self,t,original,b,n,digest):
        st=os.fstat(b.fileno())
        self.db.execute('INSERT OR REPLACE INTO checkpoints VALUES(?,?,?,?,?)',
            (t['h'],original,f'{st.st_dev}:{st.st_ino}',n,digest.hexdigest()))

    def storage(self):
        with self.disk_cache_lock:
            owner=getattr(self,'storage_owner',self)
            if owner.state==self.state and owner.lib==self.lib and time.monotonic()<getattr(owner,'storage_due',0):
                return owner.storage_cache
            result=self._storage()
            if owner.state==self.state and owner.lib==self.lib:
                owner.storage_cache=result
                owner.storage_due=self.storage_due
            return result

    def _storage(self):
        now=time.monotonic()
        disks={}
        sizes={}
        def disk(path):
            dev=path.stat().st_dev
            if dev not in disks:
                free=shutil.disk_usage(path).free
                reserve=int(env.get('RESERVE_GIB','10'))*2**30
                disks[dev]=dict(path=str(path),free=free,low=free<reserve+CHECKPOINT_BYTES,used=0)
            return disks[dev]
        try:disk(self.lib)
        except OSError:pass
        for h,name,dev,ino in self.db.execute('SELECT h,path,device,inode FROM partials'):
            try:
                path=Path(name)
                st=path.lstat()
                if (st.st_dev,str(st.st_ino))!=(dev,ino) or path.is_symlink():continue
                sizes[h]=st.st_size
                disk(path.parent)['used']+=st.st_size
            except OSError:continue
        self.storage_cache=(list(disks.values()),sizes)
        self.storage_due=now+10
        return self.storage_cache

    def stage_dir(self,t):
        parent=self.target(t).parent.parent if self.replacement(t['h']) else self.lib
        return parent/(('.bridge-backup-' if self.replacement(t['h']) else '.bridge-new-')+t['h'])

    def quarantine_part(self,t):
        h=t['h']
        if (t['error']!='无归属记录的临时文件，保留待核对' or t['phase'] not in ('local','queued','waiting')
            or not re.fullmatch('[a-f0-9]{40}|[a-f0-9]{64}',h)):
            raise Stop('不是无归属断点')
        for table in ('partials','checkpoints'):
            if self.db.execute('SELECT 1 FROM '+table+' WHERE h=?',(h,)).fetchone():
                raise Stop('已有受管断点，拒绝隔离')
        stage=self.stage_dir(t)
        part=stage/'.part'
        if (part.resolve()!=part or not part.is_file() or part.stat().st_nlink!=1 or
            os.path.lexists(stage/'.bridge') or os.path.lexists(self.target(t)/'.bridge') and
            (self.target(t)/'.bridge').read_text()==h):
            raise Stop('暂存文件异常或已发布')
        save=stage.parent/('.bridge-quarantine-'+h+'-'+secrets.token_hex(6))
        exchange(part,save,1)
        syncdir(stage)
        syncdir(stage.parent)
        self.note(t,'未删除孤立断点，已隔离至 '+save.name,level='warn')

    def discard_part(self,t):
        # Drop only an owned, unpublished partial. Never remove video, backup or sidecars.
        h=t['h']
        row=self.db.execute('SELECT * FROM partials WHERE h=?',(h,)).fetchone()
        if not row:raise Stop('无可清理的受管断点')
        path=self.stage_dir(t)/'.part'
        if (str(path)!=row['path'] or path.resolve()!=path or (path.parent/'.bridge').exists()
            or (self.target(t)/'.bridge').is_file() and (self.target(t)/'.bridge').read_text()==h):
            raise Stop('暂存路径变化或已发布，不清理')
        if t['mode']=='inbox':
            if self.identity(self.local_file(t))!=row['source']:raise Stop('源文件变化，保留断点')
        else:
            source=self.download(dict(t,phase='cleanup'))
            if not source or self.identity(source)!=row['source']:raise Stop('下载源变化，保留断点')
        if os.path.lexists(path):
            st=path.lstat()
            if (st.st_dev,str(st.st_ino),st.st_nlink)!=(row['device'],row['inode'],1) or not path.is_file():
                raise Stop('断点身份变化，拒绝删除')
            claim=path.with_name('.discard-'+secrets.token_hex(8))
            exchange(path,claim,1)
            if not os.path.samestat(st,claim.lstat()):
                exchange(claim,path,1)
                raise Stop('断点身份已变化，已撤销清理')
            claim.unlink()
            syncdir(path.parent)
        self.clear_checkpoint(h)

    def clear_checkpoint(self,h):
        self.storage_due=0
        self.db.execute('DELETE FROM checkpoints WHERE h=?',(h,))
        self.db.execute('DELETE FROM partials WHERE h=?',(h,))

    def check_prefix(self,t,f,n,digest,label):
        start=time.monotonic()
        f.seek(0)
        count=0
        while count<n:
            chunk=f.read(min(n-count,4*1024**2))
            if not chunk:raise Stop('断点读取失败')
            digest.update(chunk)
            count+=len(chunk)
            speed=count/max(0.001,time.monotonic()-start)
            self.note(t,label,round(count*100/n,1),
                      extra='%.2f / %.2f GiB · %.1f MiB/s · 剩余约 %d 秒'%(count/2**30,n/2**30,speed/2**20,(n-count)/speed))

    def resume(self,t,f,original,digest):
        row=self.db.execute('SELECT * FROM checkpoints WHERE h=?',(t['h'],)).fetchone()
        st=os.fstat(f.fileno())
        if not row:return 0
        if (row['source']!=original or row['part']!=f'{st.st_dev}:{st.st_ino}'
            or not 0<row['n']<=st.st_size<=int(original.split(':')[2]) or st.st_nlink!=1):
            raise Stop('断点与源文件或暂存文件不一致，已停止')
        self.check_prefix(t,f,row['n'],digest,'校验断点')
        if digest.hexdigest()!=row['sha'] or self.stat_identity(st)!=self.stat_identity(os.fstat(f.fileno())):
            raise Stop('断点校验不一致，保留源文件与临时文件，请检查磁盘')
        return row['n']

    def staged_video(self,t,out,original):
        if out.is_symlink() or not out.is_file():return False
        if t['mode']=='inbox':return self.inbox_copy(t['h'],out.parent)==out
        return bool(self.db.execute('SELECT 1 FROM qb_copies WHERE h=? AND name=? AND identity=? AND source=?',
                                    (t['h'],out.name,self.identity(out),original)).fetchone())

    @staticmethod
    def check_stage(temp,files,h,final=False):
        allowed=set(files)|{'.bridge'}
        if not final:allowed.update(('.meta','.part'))
        entries=list(temp.iterdir())
        if final and {p.name for p in entries}!=allowed:raise Stop('发布前暂存目录清单发生变化')
        for p in entries:
            if (p.name not in allowed or p.is_symlink() or not p.is_file()
                or (p.stat().st_nlink!=1 and p.suffix.lower() not in VIDEO)):
                raise Stop('暂存目录存在意外内容或链接')
            if p.name=='.bridge' and (p.stat().st_size!=len(h) or p.read_bytes()!=h.encode()):
                raise Stop('暂存目录已有其他发布标记')

    @contextmanager
    def guard_publish(self,t,paths):
        # An equal-length write can share the previous mtime AND ctime within
        # one kernel tick. Watch the inodes through the final metadata/Emby
        # checks, including writes through hard links, without rereading video.
        libc=ctypes.CDLL(None,use_errno=True)
        fd=libc.inotify_init1(os.O_NONBLOCK|os.O_CLOEXEC)
        if fd<0:raise Stop('无法监测暂存视频变化，暂停发布')
        try:
            # MODIFY, ATTRIB, CLOSE_WRITE, DELETE_SELF, MOVE_SELF, DONT_FOLLOW
            for path in paths:
                if libc.inotify_add_watch(fd,os.fsencode(path),0x02000c0e)<0:
                    raise Stop('无法监测待发布文件，保留副本')
            try:yield
            finally:
                try:changed=os.read(fd,4096)
                except BlockingIOError:changed=False
                if changed:
                    # Do not let a retry adopt this file via a stale receipt.
                    table='inbox_copies' if t['mode']=='inbox' else 'qb_copies'
                    self.db.execute('DELETE FROM '+table+' WHERE h=?',(t['h'],))
                    raise Stop('发布前检测到视频被修改，暂停入库并保留文件')
        finally:os.close(fd)

    @staticmethod
    def check_open_part(part,st,existing):
        # fnOS may apply the directory ACL between open(O_EXCL) and lstat.
        # Only a *new*, still-empty inode may differ in ctime. An existing
        # partial must pass the original full identity and checkpoint checks.
        path_st=part.lstat()
        if (st.st_nlink!=1 or path_st.st_nlink!=1 or not os.path.samestat(st,path_st)
                or st.st_size!=path_st.st_size or st.st_mtime_ns!=path_st.st_mtime_ns
                or (existing and st.st_ctime_ns!=path_st.st_ctime_ns)
                or (not existing and st.st_size!=0)):
            raise Stop('暂存文件已变化')

    def check_segments(self,h,dest,bundle,main,create=False):
        segments=bundle['segments']
        if (len(segments)<2 or main not in segments or len(segments)!=len(bundle['entries'])
            or {s[0] for s in segments.values()}!=set(bundle['entries'])):
            raise Stop('分段清单不完整')
        for name,(original,_) in segments.items():
            out=dest/name
            if out.parent!=dest or out.is_symlink():raise Stop('分段路径异常')
            if name==main:continue
            sig=bundle['entries'][original]
            if create and not out.exists():
                src=Path(bundle['video']).parent/original
                if src.parent!=Path(bundle['video']).parent or src.is_symlink():raise Stop('分段来源异常')
                with src.open('rb') as a,out.open('xb') as b:
                    if self.stat_identity(os.fstat(a.fileno()))!=sig:raise Stop('分段来源发生变化')
                    fcntl.ioctl(b.fileno(),0x40049409,a.fileno())
                    os.fsync(b.fileno())
                    st=os.fstat(b.fileno())
                    if st.st_size!=src.stat().st_size or st.st_nlink!=1 or self.identity(src)!=sig:
                        raise Stop('分段克隆失败')
                    self.db.execute('INSERT OR REPLACE INTO segment_copies VALUES(?,?,?,?)',
                                    (h,name,sig,self.stat_identity(st)))
            if not out.is_file() or not self.db.execute(
                'SELECT 1 FROM segment_copies WHERE h=? AND name=? AND source=? AND identity=?',
                (h,name,sig,self.identity(out))).fetchone():raise Stop('分段文件已变化，保留下载副本')

    def publish(self,t,video,meta):
        dest=self.target(t)
        plan=self.replacement(t['h'])
        temp=self.lib/('.bridge-'+('backup-' if t['mode']=='upgrade' else 'new-')+t['h'])
        if t['mode']=='upgrade':raise Stop('旧升级任务请取消后重新提交，须由 Emby 核对原版')
        if plan:
            temp=dest.parent.parent/('.bridge-backup-'+t['h'])
            if env.get('LTX_REPLACE')!='yes':raise Stop('已关闭覆盖，保留原版')
            if temp.parent.stat().st_dev!=dest.stat().st_dev:raise Stop('旧版备份必须与原片同盘')
        if temp.is_symlink() or dest.is_symlink(): raise Stop('路径不可为符号链接')
        if not plan and t['mode'] in ('new','inbox'):
            # New data only: RENAME_NOREPLACE plus live targeted lookup and
            # cached provider/path matches. Replacements always use a fresh catalog.
            hits=self.initial_hits(t['code'])
            if hits and not self.independent(t['h']) and (not self.separate(t['h']) or any(x['ltx']==(t['src']=='LTX') for x in hits)):
                raise Stop('下载期间已入库，停止写入')
        if not plan and dest.exists(): raise Stop('目标已存在')
        temp.mkdir(exist_ok=True)
        stem=t['code']+('-LTX' if t['src']=='LTX' else '')
        main=stem+video.suffix.lower()
        files={main:video}
        original=self.identity(video)
        size_px=self.dimensions(video)
        if not size_px or min(size_px)<=0:
            if video.suffix.lower()!='.iso' or plan or not disc_header(video):
                raise Stop('无法确认视频分辨率或光盘结构，保留源文件')
            self.note(t,'已识别光盘镜像，分辨率未知，保留 ISO 并禁止覆盖',level='warn')
            size_px=None
        if self.separate(t['h']) and t['src']!='LTX' and (not size_px or not uhd(*size_px)):
            raise Stop('普通版未达到 4K，停止自动并存')
        if size_px:self.note(t,'视频分辨率 %d × %d'%size_px+(' · 4K' if uhd(*size_px) else ''))
        if t['mode']=='inbox' and t['src']=='LTX' and self.normal_inbox(t['h']):
            raise Stop('普通版目录禁止 LTX 覆盖')
        if t['mode']=='inbox' and self.local_file(t)!=video:raise Stop('导入路径不匹配')
        siblings=os.listdir(video.parent) if t['mode']=='inbox' else []
        series_title=t['mode']!='inbox' and kirari_code(video.stem)==t['code']
        segments=self.download_bundle.get('segments') if t['mode']!='inbox' else None
        if segments and (plan or segments.get(main,[None])[0]!=video.name):raise Stop('分段主文件不匹配')
        if (split_hint(video.stem) and not series_title and not segments) or video.name in grouped_parts(siblings):
            raise Stop('疑似分卷影片，需人工确认完整性')
        artwork=ART
        if self.pending_art(t):
            if plan or not self.valid_text(t,meta):raise Stop('待补图任务资料异常')
            artwork=('movie.nfo',)
        files.update({name:meta/name for name in artwork})
        if plan:
            entries=dict(json.loads(plan['signature'])[2])
            subs=self.subtitle_map(entries,stem)
            for name,original_name in subs:
                sub=dest/original_name
                if sub.is_symlink() or self.identity(sub)!=entries[original_name]:raise Stop('原字幕变化，停止覆盖')
                files[name]=sub
            if subs:
                old_video=next(dest/n for n in entries if Path(n).suffix.lower() in
                    VIDEO)
                before,after=duration(old_video),duration(video)
                self.note(t,f'迁移外挂字幕：{len(subs)} 个文件')
                if not before or not after or abs(before-after)>5:
                    self.note(t,'版本时长不同或无法确认，已保留字幕，请核对时间轴',level='warn')
        incoming={}
        if t['mode']=='inbox':
            incoming=self.inbox_subtitles(video,siblings,stem)
            for name,(source,_) in incoming.items():
                if any(name.casefold()==n.casefold() for n in files):
                    raise Stop('导入字幕和原版冲突，保留两边待核对')
                files[name]=source
            if incoming:self.note(t,f'导入同名外挂字幕：{len(incoming)} 个文件，保留源字幕')
        else:
            if self.download_bundle['h']!=t['h'] or self.download_bundle['video']!=str(video):raise Stop('下载来源不匹配')
            for name,orig in self.download_bundle['subs'].items():
                if any(name.casefold()==n.casefold() for n in files):
                    raise Stop('下载字幕和原版冲突，保留两边待核对')
                files[name]=video.parent/orig
            self.add_subtitle(t,stem,files)
        extra={name:video.parent/v[0] for name,v in (segments or {}).items() if name!=main}
        self.check_stage(temp,{**files,**extra},t['h'])
        if (temp/main).exists() and not self.staged_video(t,temp/main,original):
            raise Stop('已有同名暂存视频但写入记录不匹配，保留文件待核对')
        (temp/'.meta').unlink(missing_ok=True)
        reserve=int(env.get('RESERVE_GIB','10'))*2**30
        self.note(t,'检查目标盘空间和写入条件')
        sidecars=sum(p.stat().st_size for p in files.values() if p!=video)
        if shutil.disk_usage(temp).free<reserve+sidecars: raise Stop('目标盘空间不足')
        moved=False
        # Prepare all sidecars before moving the sole copy of the video.
        for name,source in sorted(files.items(),key=lambda pair:pair[1]==video):
            out=temp/name
            inbox_video=t['mode']=='inbox' and source==video
            if out.exists() and out.stat().st_size==source.stat().st_size:
                # A leftover file of the same length is not proof that we copied this source.
                if source!=video:
                    if self.file_hash(out)==self.file_hash(source):continue
                elif self.staged_video(t,out,original):continue
            if out.exists() and (source==video or out.suffix.lower() in SUBS):
                raise Stop('同名暂存视频或字幕已变化，保留文件待核对')
            if inbox_video and not out.exists() and not (temp/'.part').exists():
                moved=self.try_move(t,video,out,original)
                if moved:continue
                self.note(t,'跨盘移动：顺序写入，收录后清理源视频')
            part=temp/('.part' if source==video else '.meta')
            offset=0
            digest=hashlib.sha256()
            existing=source==video and part.exists()
            def safe_open(path,flags):return os.open(path,flags|os.O_NOFOLLOW,0o600)
            with source.open('rb') as a,open(part,'r+b' if existing else 'x+b',opener=safe_open) as b:
                if source==video:
                    if self.stat_identity(os.fstat(a.fileno()))!=original:raise Stop('源视频已变化，停止写入')
                    st=os.fstat(b.fileno())
                    self.check_open_part(part,st,existing)
                    if existing:
                        owner=self.db.execute('SELECT device,inode,source FROM partials WHERE h=?',(t['h'],)).fetchone()
                        if owner and tuple(owner)!=(st.st_dev,str(st.st_ino),original):raise Stop('暂存文件身份变化，已停止')
                        if not owner and not self.db.execute('SELECT 1 FROM checkpoints WHERE h=?',(t['h'],)).fetchone():
                            raise Stop('无归属记录的临时文件，保留待核对')
                    else:self.clear_checkpoint(t['h'])
                    self.db.execute('INSERT OR REPLACE INTO partials VALUES(?,?,?,?,?)',
                                    (t['h'],str(part),st.st_dev,str(st.st_ino),original))
                    self.storage_due=0
                    if existing:
                        offset=self.resume(t,b,original,digest)
                        if self.identity(part)!=self.stat_identity(st):raise Stop('校验后暂存文件已变化')
                        b.truncate(offset)
                        b.seek(offset)
                        a.seek(offset)
                        if offset:self.note(t,'断点校验通过，继续顺序写入',extra=str(offset))
                size=source.stat().st_size
                if source==video:self.note(t,'写入视频',round(offset*100/size,1))
                else:self.note(t,'写入元数据及图片')
                cloned=False
                if not offset and source==video and os.fstat(a.fileno()).st_dev==os.fstat(b.fileno()).st_dev:
                    try:
                        fcntl.ioctl(b.fileno(),0x40049409,a.fileno())  # Linux FICLONE
                        cloned=True
                    except OSError as ex:
                        if ex.errno not in (errno.EXDEV,errno.EOPNOTSUPP,errno.ENOTTY,errno.EINVAL,errno.ENOSYS):raise
                if source==video and self.thunder.direct(t['h']):
                    if not cloned:raise Stop('目标盘不支持文件克隆，已保留原文件，未重复写入')
                    self.note(t,'目标盘克隆完成，未重复复制视频')
                if not cloned:
                    if source==video and shutil.disk_usage(temp).free<reserve+sidecars+source.stat().st_size-offset:
                        raise Stop('目标盘空间不足')
                    if source==video:
                        copied=checkpoint=offset
                        last=0
                        while chunk:=a.read(4*1024**2):
                            copied+=b.write(chunk)
                            digest.update(chunk)
                            if copied-checkpoint>=CHECKPOINT_BYTES:
                                if shutil.disk_usage(temp).free<reserve+size-copied:
                                    raise Stop('目标盘剩余空间不足，已暂停写入')
                                b.flush()
                                os.fsync(b.fileno())
                                self.save_checkpoint(t,original,b,copied,digest)
                                checkpoint=copied
                            if time.monotonic()-last>=0.5 or copied==size:
                                self.note(t,'写入视频',round(copied*100/size,1),extra='%.2f / %.2f GiB'%(copied/2**30,size/2**30))
                                last=time.monotonic()
                    else:shutil.copyfileobj(a,b)
                if source==video:self.note(t,'同步视频到磁盘',100)
                b.flush()
                os.fsync(b.fileno())
                final=os.fstat(b.fileno())
                if offset:
                    check=hashlib.sha256()
                    self.check_prefix(t,b,size,check,'续写完成，复核成片')
                    if check.digest()!=digest.digest():raise Stop('续写成片校验失败，已保留源文件')
                if source==video and self.stat_identity(os.fstat(a.fileno()))!=original:raise Stop('源视频已变化')
                if (final.st_size!=source.stat().st_size or final.st_nlink!=1 or
                    self.stat_identity(final)!=self.identity(part) or part.is_symlink()):raise Stop('暂存文件发生变化')
                if source==video or out.suffix.lower() in SUBS:
                    try:exchange(part,out,1)
                    except FileExistsError as exc:raise Stop('写入期间出现同名视频或字幕，未覆盖') from exc
                else:part.replace(out)
                receipt=self.stat_identity(os.fstat(b.fileno()))
                if out.is_symlink() or self.identity(out)!=receipt:raise Stop('发布文件身份变化')
            if source==video and not inbox_video:
                self.db.execute('INSERT OR REPLACE INTO qb_copies VALUES(?,?,?,?)',
                                (t['h'],name,receipt,original))
            if inbox_video:
                self.db.execute('INSERT OR REPLACE INTO inbox_copies VALUES(?,?,?)',
                                (t['h'],name,receipt))
        if (temp/'.part').exists():raise Stop('暂存目录有未处理断点')
        self.clear_checkpoint(t['h'])
        watched=[temp/main] if moved else [temp/main,video]
        if segments:
            self.note(t,'分卷参数不同，按 %d 段独立保留，逐段核对 Emby'%len(segments))
            self.check_segments(t['h'],temp,self.download_bundle,main,True)
            watched.extend(extra.values())
            watched.extend(temp/name for name in extra)
            files.update(extra)
        with self.guard_publish(t,watched):
            if segments:self.check_segments(t['h'],temp,self.download_bundle,main)
            if size_px:mark_quality(temp/'movie.nfo',size_px)
            if t['src']=='LTX':mark_ltx(temp/'movie.nfo')
            if not moved and self.identity(video)!=original:
                raise Stop('源视频在写入期间变化，保留暂存文件，未入库')
            for name,(src,sig) in incoming.items():
                if (src.is_symlink() or self.identity(src)!=sig or (temp/name).is_symlink()
                        or self.file_hash(temp/name)!=self.file_hash(src) or self.identity(src)!=sig):
                    raise Stop('导入字幕在写入期间变化，保留源文件')
            if t['mode']!='inbox':self.check_download(t,temp)
            if not os.path.lexists(temp/'.bridge'):
                with (temp/'.meta').open('xb') as mark:
                    mark.write(t['h'].encode())
                    mark.flush()
                    os.fsync(mark.fileno())
                exchange(temp/'.meta',temp/'.bridge',1)
            syncdir(temp)
            self.note(t,'发布前核对原版及目录')
            if plan:
                if self.ordinary(t['code'],self.matches(t['code']))!=tuple(plan)[1:]:
                    raise Stop('普通版在写入期间发生变化，未覆盖')
                self.save_clips(t,plan)
            self.check_stage(temp,files,t['h'],final=True)
            if not self.staged_video(t,temp/main,original):raise Stop('暂存视频已变化，停止发布')
        if plan:
            self.track_old(t,dest,temp/main)
            exchange(temp,dest)
            syncdir(temp.parent)
            _,approved_dir,approved_files=json.loads(plan['signature'])
            self.check_backup(temp,approved_dir.split(':')[:2],dict(approved_files),{})
        else: exchange(temp,dest,1)  # RENAME_NOREPLACE
        syncdir(dest.parent)

    def refresh_movie_folder(self,t,plan):
        # The old item can disappear between the media notification and this lookup.
        try:
            item=str(json.loads(plan['signature'])[0])
            def by_id(i):
                rows=self.emby('Items',params=dict(Ids=i,StartIndex=0,Limit=1,Fields='ParentId,Path')).json()['Items']
                return rows[0] if len(rows)==1 and str(rows[0].get('Id'))==i else {}
            parent=str(by_id(item).get('ParentId',''))
            if not parent.isdecimal():return
            folder=by_id(parent)
            if folder.get('Type')!='Folder' or folder.get('Path')!=plan['alias']:return
            self.note(t,'请求 Emby 单独扫描影片目录')
            self.emby('Items/'+parent+'/Refresh',data={},params=dict(Recursive='true',
                MetadataRefreshMode='Default',ImageRefreshMode='Default',
                ReplaceAllMetadata='false',ReplaceAllImages='false'))
        except (Stop,requests.RequestException,ValueError,KeyError,IndexError) as exc:
            self.note(t,'目录刷新未确认，继续核对索引：'+type(exc).__name__,level='warn')

    def notify_library(self,t,dest):
        plan=self.replacement(t['h'])
        self.note(t,'通知 Emby 更新媒体库')
        self.emby('Library/Media/Updated',data=json.dumps({'Updates':[{
            'Path':plan['alias'] if plan else env['EMBY_LIBRARY'].rstrip('/')+'/'+dest.name,
            'UpdateType':'Modified' if plan or t['mode']=='upgrade' else 'Created'}]}),
            headers={'Content-Type':'application/json'})
        if plan:self.refresh_movie_folder(t,plan)
        folder_id=env.get('EMBY_FOLDER_ID','')
        if folder_id:
            if not folder_id.isdecimal(): raise Stop('Invalid Emby folder ID')
            self.emby('Items/'+folder_id+'/Refresh',data={},params=dict(
                Recursive='false',MetadataRefreshMode='Default',ImageRefreshMode='Default',
                ReplaceAllMetadata='false',ReplaceAllImages='false'))

    def indexed_or_wait(self,t,dest):
        h=t['h']
        now=int(time.time())
        row=self.db.execute('SELECT * FROM index_wait WHERE h=?',(h,)).fetchone()
        started,due,tries=(row['started'],row['due'],row['tries']) if row else (now,now+300,0)
        if not row:self.db.execute('INSERT INTO index_wait VALUES(?,?,?,?)',(h,started,due,0))
        # Poll for completed metadata independently of expensive scan notifications.
        present=False
        try:
            # During Emby's library monitor delay, searching spelling variants
            # on every poll repeats the same empty queries. Keep explicit checks,
            # cleanup, periodic reconciliation and re-notifications exhaustive.
            quick=(row is not None and t['phase']=='indexing' and now<due
                   and now-started<1800 and now<self.index_full_due.get(h,0))
            result=self.verify_item(h,quick)
            if result['indexed']:
                self.index_full_due.pop(h,None)
                self.db.execute('DELETE FROM index_wait WHERE h=?',(h,))
                return result
            if not quick:
                self.index_full_due={k:v for k,v in self.index_full_due.items() if v>now}
                self.index_full_due[h]=now+60
            present=result.get('present',False)
        except (requests.RequestException,Stop) as exc:
            if isinstance(exc,Stop) and not str(exc).startswith('接口 HTTP 5'):raise
            self.note(t,'Emby 暂不可达，保留文件并稍后核对',level='warn')
            if now-started>=1800:raise Stop('Emby 核对超时，保留文件，请检查连接后重试')
            return None
        if now-started>=1800:raise Stop('Emby 收录核对超时，保留现有文件，请检查媒体库后重试')
        # A due notification must not force exhaustive searches on every
        # subsequent poll once Emby sees the path or our retries are spent.
        if now>=due and (present or tries>=2):
            self.db.execute('UPDATE index_wait SET due=? WHERE h=?',(now+60,h))
        elif now>=due:
            tries+=1
            due=now+300
            self.db.execute('UPDATE index_wait SET due=?,tries=? WHERE h=?',(due,tries,h))
            try:self.notify_library(t,dest)
            except (requests.RequestException,Stop):
                self.note(t,'重新通知失败，将继续核对',level='warn')
        if result.get('total'):
            self.note(t,'Emby 已核对 %d/%d 段，等待剩余分段'%(result['verified'],result['total']))
            return None
        self.note(t,'Emby 已发现文件，等待媒体信息和大小' if present else '等待 Emby 发现影片路径',extra=f'已等 {now-started} 秒 · 重新通知 {tries} 次')
        return None

    def step(self,t):
        if t['phase']=='waiting' and t['mode'] in ('new','version'):
            # Progress lives in SQLite. Don't touch the library disk for every
            # poll. Retain the normal recovery and policy checks for receipts
            # and replacements whose authorization may have changed.
            job=self.thunder.row(t['h'])
            if (job and not self.db.execute('SELECT 1 FROM qb_copies WHERE h=?',(t['h'],)).fetchone()
                    and (env.get('LTX_REPLACE')=='yes' or not self.replacement(t['h']))):
                if not job['ready']:
                    self.thunder.download(t,job,Stop)
                    return 'waiting'
                # Avoid re-probing completed files while a different job owns
                # the writer. The final locked admission check remains mandatory.
                if self.thunder.transfer_active():
                    self.note(t,'等待迅雷完成目标盘顺序写入')
                    return 'waiting'
        dest=self.target(t)
        mark=dest/'.bridge'
        if t['phase']=='indexing':
            checked=self.indexed_or_wait(t,dest)
            if not checked:return 'indexing'
            if t['mode']=='upgrade' or self.replacement(t['h']):
                self.restore_clips(t,str(checked['id']))
                self.note(t,'Emby 已确认新版，清理原版')
                self.retire(t,dest)
            if t['mode']=='inbox':
                self.remove_import_source(t,dest)
                return 'done'
            if self.thunder.row(t['h']):return 'cleanup'
            return 'done'
        if t['phase']=='cleanup':
            job=self.thunder.row(t['h'])
            if job:
                if not self.indexed_or_wait(t,dest):return 'cleanup'
                return self.thunder.cleanup(t,job,dest,Stop)
            raise Stop('旧下载任务无法自动清理，保留文件，请核对后结束')
        if not (mark.is_file() and mark.read_text()==t['h']):
            if t['mode']=='upgrade':raise Stop('旧升级任务请取消后重新提交，须由 Emby 核对原版')
            if self.replacement(t['h']) and env.get('LTX_REPLACE')!='yes':
                raise Stop('已关闭覆盖，保留原版')
            if t['phase']=='notify': raise Stop('已发布目录丢失')
            if t['mode']=='inbox':self.recover_move(t)
            if t['phase'] in ('local','queued'):self.note(t,'检查 Emby 同番号和版本')
            if self.independent(t['h']):
                if t['mode']!='inbox' or self.replacement(t['h']):raise Stop('独立版本不能覆盖')
            elif t['mode'] in ('inbox','new') and t['src']=='LTX' and t['phase'] in ('local','queued') and not self.replacement(t['h']):
                hits=(self.initial_hits(t['code']) if t['mode']=='inbox' else
                      self.matches(t['code'],rows=self.candidates(t['code']).values()))
                if not hits and t['mode']!='inbox' and (self.lib/t['code']).exists():
                    hits=self.matches(t['code'])
                if hits:
                    if any(x['ltx'] for x in hits):return 'skipped'
                    if env.get('LTX_REPLACE')!='yes':
                        if not self.indexed_uhd(hits):return 'skipped'
                        details=None
                    else:details=self.ordinary(t['code'],hits)
                    if details is None or self.separate(t['h']):
                        self.db.execute('INSERT OR IGNORE INTO coexist VALUES(?)',(t['h'],))
                        self.note(t,'原版为 4K 或清晰度无法确认，LTX 单独入库')
                        dest=self.target(t)
                    else:
                        self.db.execute('INSERT INTO replacements VALUES(?,?,?,?)',(t['h'],*details))
                        dest=Path(details[0])
            elif t['mode']=='inbox' and t['src']!='LTX':
                hits=self.initial_hits(t['code'])
                if not hits and (self.lib/t['code']).exists():
                    raise Deferred('同名目录存在，等待 Emby 索引后复核版本')
                if hits:
                    size=self.dimensions(self.local_file(t))
                    if not hits or not all(x['ltx'] for x in hits) or not size or not uhd(*size):
                        return 'skipped'
                    self.db.execute('INSERT OR IGNORE INTO coexist VALUES(?)',(t['h'],))
                    dest=self.target(t)
                    if dest.exists():return 'skipped'
                    self.note(t,'已有 LTX，普通版 4K 单独入库')
            if t['mode']=='inbox':
                self.note(t,'检查导入文件是否完整')
            # Pin new transfers to the filesystem used by publish(). Never redirect
            # an already assigned SSD job, even if its first block has not arrived.
            if t['mode']!='inbox' and t['phase'] in ('queued','deferred'):
                job=self.thunder.row(t['h'])
                if job and not job['tid'] and not job['files'] and not self.thunder.direct(t['h']):
                    self.thunder.prepare(t['h'],self.stage_dir(t).parent)
            video=self.local_file(t) if t['mode']=='inbox' else self.download(t)
            if not video: return 'waiting'
            meta=None
            if t['src']=='LTX' and (self.replacement(t['h']) or t['mode']=='upgrade'):
                self.note(t,'检查原版元数据和封面')
                meta=self.reuse(t)
            if not meta:meta=self.scrape(t)
            self.note(t,'检查入库位置和重复影片')
            try:
                with self.thunder.library_write():self.publish(t,video,meta)
            except Exception:
                published=dest/'.bridge'
                if t['mode']=='inbox' and not (published.is_file() and published.read_text()==t['h']):
                    self.recover_move(t)
                raise
            # Short-lived catalog remains a hint. Live lookup covers new items.
        if t['phase']!='notify':
            self.db.execute("UPDATE tasks SET phase='notify' WHERE h=?",(t['h'],))
        self.notify_library(t,dest)
        for name in ('movie.nfo','thumb.jpg','fanart.jpg','poster.jpg','ready','empty.toml'):
            (self.state/t['h']/name).unlink(missing_ok=True)
        row=self.db.execute('SELECT url FROM ltx_subtitles WHERE h=?',(t['h'],)).fetchone()
        if row:
            path=self.state/t['h']/('subtitle-'+hashlib.sha256(row[0].encode()).hexdigest()+'.srt')
            path.unlink(missing_ok=True)
        return 'indexing'

    @staticmethod
    def stat_identity(st):
        return f'{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_mtime_ns}:{st.st_ctime_ns}'

    @staticmethod
    def identity(path):
        return Bridge.stat_identity(path.stat())

    def inbox_copy(self,h,dest):
        row=self.db.execute('SELECT name,identity FROM inbox_copies WHERE h=?',(h,)).fetchone()
        if not row:return None  # Published by an older release: never infer permission to delete.
        file=dest/row['name']
        if (file.parent!=dest or dest.is_symlink() or file.is_symlink() or not file.is_file()
                or self.identity(file)!=row['identity']):
            raise Stop('入库视频已变化，不清理导入源文件')
        return file

    def remove_import_source(self,t,dest):
        h=t['h']
        if self.db.execute('SELECT 1 FROM moves WHERE h=?',(h,)).fetchone():
            self.note(t,'Emby 已确认同盘移动，不再操作原路径')
            return
        record=self.db.execute('SELECT path,identity FROM imports WHERE h=?',(h,)).fetchone()
        if not record or not re.fullmatch('[0-9a-f]{64}',h):
            raise Stop('导入记录缺失，未删除源文件')
        path=Path(record['path'])
        expected=record['identity']
        if hashlib.sha256(('watch:'+str(path)+':'+expected).encode('utf8','surrogateescape')).hexdigest()!=h:
            raise Stop('导入记录不匹配，未删除源文件')
        root=self.inbox_root(path)
        if (root is None or not path.is_absolute() or not path.parent.is_relative_to(root) or path.parent.resolve()!=path.parent
                or dest.is_relative_to(root) or root.is_relative_to(dest)):
            self.note(t,'导入路径已变化，未删除源文件',level='warn')
            return
        copy=self.inbox_copy(h,dest)
        if not copy:
            self.note(t,'旧任务没有写入记录，保留导入源文件',level='warn')
            return
        if copy.stat().st_size!=int(expected.split(':')[2]) or (dest/'.bridge').read_text()!=h:
            raise Stop('入库记录不匹配，未删除源文件')
        # Claim the directory entry without overwriting another file. A retry after a
        # crash finishes only the claimed inode, never a new arrival at the old name.
        pending='.bridge-clean-'+h
        self.note(t,'Emby 已确认收录，清理导入源视频')
        try:
            try:fd=os.open(path.parent,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY)
            except FileNotFoundError:
                self.note(t,'导入子目录已移走，无需清理')
                return
            try:
                def signature(name):
                    try:return self.stat_identity(os.stat(name,dir_fd=fd,follow_symlinks=False))
                    except FileNotFoundError:return None
                claimed=False
                if signature(pending) is None:
                    current=signature(path.name)
                    if current is None:
                        self.note(t,'导入源文件已移走，无需清理')
                        return
                    if current!=expected or os.path.samestat(os.fstat(fd),dest.stat()):
                        self.note(t,'导入源文件已变化，保留当前文件',level='warn')
                        return
                    exchange(path.name,pending,1,fd)
                    claimed=True
                # rename changes ctime; device, inode, size and mtime must remain identical.
                moved=signature(pending)
                if not moved or moved.rsplit(':',1)[0]!=expected.rsplit(':',1)[0]:
                    if claimed and moved:
                        exchange(pending,path.name,1,fd)
                        self.note(t,'清理时源文件发生变化，已还原文件名，未删除',level='warn')
                        return
                    raise Stop('清理时源文件发生变化，未删除，请核对 '+pending)
                if self.inbox_copy(h,dest)!=copy:raise Stop('入库记录已变化，暂停清理')
                os.unlink(pending,dir_fd=fd)
                os.fsync(fd)
            finally:os.close(fd)
        except OSError as exc:
            raise Stop('已入库，清理导入源文件失败，请检查目录权限后重试：'+type(exc).__name__) from exc
        self.note(t,'已删除导入源视频')

    @staticmethod
    def inbox_root(path):
        for key in ('WATCH_DIR','WATCH_NORMAL_DIR'):
            if env.get(key):
                root=Path(env[key]).resolve()
                if path.parent.is_relative_to(root):return root
        return None

    def normal_inbox(self,h):
        if not env.get('WATCH_NORMAL_DIR'):return False
        row=self.db.execute('SELECT path FROM imports WHERE h=?',(h,)).fetchone()
        return bool(row and Path(row[0]).is_relative_to(Path(env['WATCH_NORMAL_DIR']).resolve()))

    def local_file(self,t):
        record=self.db.execute('SELECT path,coalesce(restored,identity) AS identity FROM imports LEFT JOIN moves USING(h) WHERE h=?',(t['h'],)).fetchone()
        if not record:raise Stop('未启用导入目录')
        path=Path(record['path'])
        if (not path.is_file() or path.resolve()!=path or
            self.inbox_root(path) is None or
            self.identity(path)!=record['identity']):raise Stop('源文件已移动或变化，请取消旧任务后重新扫描')
        return path

    def scan(self):
        seen={}
        reports=[]
        # Keep only hashes seen in the current directories, never load all historic imports.
        known=getattr(self,'known_inputs',set())
        for key,label in [('WATCH_DIR','原目录'),('WATCH_NORMAL_DIR','普通版')]:
            if not env.get(key):continue
            try:
                report=self.scan_one(Path(env[key]).resolve(strict=True),key=='WATCH_NORMAL_DIR',seen,known)
            except (OSError,Stop) as exc:
                report=str(exc) if isinstance(exc,Stop) else '无法读取目录'
                self.note(dict(h='',code='目录扫描'),label+'：'+report,level='error')
            reports.append(label+'：'+report)
        self.known_inputs=known.intersection(seen)
        self.observed=seen
        self.watch_info=time.strftime('%H:%M:%S')+' · '+' ｜ '.join(reports)

    def scan_one(self,root,normal,seen,known):
        if not root.is_dir() or not os.access(root,os.R_OK|os.X_OK):raise Stop('导入目录不可读')
        if any(root==x or root in x.parents or x in root.parents for x in (self.lib,self.state,self.ssd,self.tmp)):
            raise Stop('导入目录与工作目录重叠')
        pending=ignored=added=duplicates=errors=blocked=0
        now=time.monotonic()
        delay=int(env.get('WATCH_STABLE','120'))
        def unreadable(_):
            nonlocal errors
            errors+=1
        for folder,subdirs,names in os.walk(root,onerror=unreadable):
            subdirs[:]=[x for x in subdirs if not x.startswith('.') and not (Path(folder)/x).is_symlink()]
            ambiguous=grouped_parts(names)
            for name in names:
                if name in ambiguous:
                    ignored+=1
                    continue
                path=Path(folder)/name
                if name.startswith('.') or path.suffix.lower() not in VIDEO:continue
                if re.search(r'(?i)(?:^|[_. -])(sample|trailer|partial|part|tmp)(?:[_. -]|$)',name):continue
                try:
                    if path.is_symlink() or not path.is_file() or path.resolve()!=path or not path.stat().st_size:continue
                    signature=self.identity(path)
                except OSError:
                    errors+=1
                    continue
                code=filename_code(path.stem)
                if not code:
                    ignored+=1
                    continue
                h=hashlib.sha256(('watch:'+str(path)+':'+signature).encode('utf8','surrogateescape')).hexdigest()
                first=self.observed.get(h,now)
                seen[h]=first
                if first==now or now-first<delay:
                    pending+=1
                    continue
                source='JavDB' if normal else 'LTX' if env.get('WATCH_LTX')=='yes' or re.search(r'(?i)(?<![a-z0-9])ltx(?![a-z0-9])',name) else 'JavDB'
                with gate:
                    if (h in known or self.db.execute('SELECT 1 FROM tasks WHERE h=? UNION ALL SELECT 1 FROM ignored_imports WHERE h=?',(h,h)).fetchone()
                            or self.db.execute('SELECT 1 FROM moves JOIN imports USING(h) WHERE restored=? AND path=? LIMIT 1',(signature,str(path))).fetchone()):
                        known.add(h)
                        duplicates+=1
                        continue
                    conflicts=self.db.execute("""SELECT h FROM tasks WHERE code=? AND phase NOT IN ('done','skipped','cancelled')
                        AND NOT (mode='new' AND phase='waiting' AND error='下载任务已被移除')""",(code,)).fetchall()
                    if conflicts and (not normal or len(conflicts)!=1):
                        blocked+=1
                        continue
                    owned=source!='LTX' and self.upgradable(self.lib/code,code)
                    # Prefer a stable ordinary local file over an unclaimed ordinary
                    # download. Preserve the original source and all retry metadata.
                    # Do not include an Agent receipt in the scan's rollback.
                    with self.thunder.lock:
                        self.db.execute('SAVEPOINT admit_local')
                        try:
                            if conflicts:
                                old=conflicts[0][0]
                                changed=self.db.execute("""UPDATE tasks SET phase='skipped'
                                    WHERE h=? AND phase='queued' AND error='' AND src='JavDB' AND mode='new'
                                    AND h IN (SELECT j.h FROM thunder_jobs j JOIN thunder_space b USING(h)
                                        JOIN thunder_source s USING(h) WHERE j.h=? AND j.tid='' AND j.ready=0
                                        AND j.files='' AND j.detail='' AND b.received=0 AND b.finished=0
                                        AND s.authorized=0 AND s.ack=0)
                                    AND h NOT IN (SELECT h FROM thunder_yields WHERE state!='moved' OR confirmed!=0)
                                    AND h NOT IN (SELECT h FROM thunder_parts)
                                    AND h NOT IN (SELECT replacement FROM thunder_pauses WHERE replacement IS NOT NULL)
                                    """,(old,old)).rowcount
                                if not changed:
                                    blocked+=1
                                    continue
                            self.db.execute('INSERT OR IGNORE INTO imports VALUES(?,?,?)',(h,str(path),signature))
                            self.db.execute("INSERT INTO tasks VALUES(?,?,?,'inbox',?,'')",(h,code,source,'skipped' if owned else 'local'))
                        except BaseException:
                            self.db.execute('ROLLBACK TO admit_local')
                            raise
                        finally:self.db.execute('RELEASE admit_local')
                    if conflicts:
                        self.note(dict(h=old,code=code),'普通版目录已有稳定文件，跳过未接单下载，保留链接',level='skip')
                    known.add(h)
                    if owned:
                        self.note(dict(h=h,code=code),'已有受管普通版，可选择独立并存',level='skip')
                        duplicates+=1
                        continue
                    self.note(dict(h=h,code=code),'文件已稳定，按 '+source+' 排队')
                    added+=1
        return f'新增 {added} · 等待稳定 {pending} · 同番号任务占用 {blocked} · 已处理或重复 {duplicates} · 番号不明或分卷 {ignored} · 不可读 {errors}'

    def reconcile_late_index(self):
        # Recheck one timed-out publication at a time. Never resend scan
        # notifications or release a download on a missing or partial match.
        now=int(time.time())
        row=self.db.execute('''SELECT t.* FROM index_wait w JOIN tasks t USING(h)
            WHERE t.phase='indexing' AND t.error IN (?,?)
            AND w.started BETWEEN ? AND ? AND w.due<=?
            ORDER BY w.due LIMIT 1''',('Emby 收录核对超时，保留现有文件，请检查媒体库后重试',
            'Emby 核对超时，保留文件，请检查连接后重试',now-86400,now-2700,now)).fetchone()
        if not row:return
        h=row['h']
        self.db.execute('UPDATE index_wait SET due=? WHERE h=?',(now+900,h))
        try:
            if not self.verify_item(h)['indexed']:return
        except (requests.RequestException,Stop,OSError,KeyError,ValueError):return
        if self.db.execute("UPDATE tasks SET error='' WHERE h=? AND phase='indexing' AND error=?",
                           (h,row['error'])).rowcount:
            self.note(row,'Emby 延迟收录已确认，恢复正常入库核对')

    def cycle(self):
        self.reconcile_late_index()
        if time.monotonic()>=getattr(self,'check_after',0):self.check_library()
        if time.time()>=self.next_probe:self.probe()
        if time.time()>=self.next_prune:
            try:self.prune_cache()
            except OSError:pass
        retry_used=False
        if (env.get('WATCH_DIR') or env.get('WATCH_NORMAL_DIR')) and time.monotonic()>=self.next_scan:
            self.next_scan=time.monotonic()+int(env.get('WATCH_INTERVAL','60'))
            try:self.scan()
            except Exception as exc:
                self.watch_info=str(exc) if isinstance(exc,Stop) else '扫描失败：'+type(exc).__name__
                self.note(dict(h='',code='目录扫描'),self.watch_info,level='error')
        local_busy=False
        self.retry_turn=not getattr(self,'retry_turn',True)
        limit=int(env.get('MAX_DOWNLOADS','1'))
        active,priority,borrowed=self.thunder.admissions(limit)
        tasks=self.db.execute('''SELECT tasks.*,y.state AS rotation,j.h IS NOT NULL AS assigned
            FROM tasks LEFT JOIN deferred USING(h)
            LEFT JOIN thunder_yields y ON y.h=tasks.h
            LEFT JOIN thunder_jobs j ON j.h=tasks.h
            LEFT JOIN thunder_space s ON s.h=tasks.h
            WHERE tasks.phase NOT IN ('done','cancelled','skipped') AND tasks.error=''
            AND coalesce(y.confirmed,0)=0
            AND (phase!='deferred' OR coalesce(due,0)<=?)
            ORDER BY CASE WHEN phase='waiting' AND j.ready=1 THEN 0
                     WHEN phase='queued' THEN 1 ELSE 2 END,
                     CASE WHEN phase='queued' AND tasks.h=? THEN 0 ELSE 1 END,
                     coalesce(s.finished,0),
                     (phase='deferred')!=?,coalesce(due,0),mode='inbox',
                     CASE WHEN phase='queued' AND y.state='moved' THEN 1 ELSE 0 END,
                     CASE WHEN phase='queued' AND y.state='moved' THEN y.id ELSE tasks.rowid END''',
            (int(time.time()),priority,int(self.retry_turn))).fetchall()
        for t in tasks:
            if t['phase']=='deferred' and retry_used:continue
            if (self.thunder.online() and t['phase'] in ('local','waiting','deferred','queued')
                    and not (t['assigned'] and t['phase'] in ('queued','waiting')) and self.db.execute(
                    "SELECT 1 FROM thunder_targets JOIN thunder_jobs j USING(h) JOIN tasks t USING(h) "
                    "WHERE j.ready=0 AND j.files!='' AND t.phase='waiting' AND t.error='' AND t.h!=? LIMIT 1",
                    (t['h'],)).fetchone()):
                self.note(t,'等待迅雷完成目标盘顺序写入')
                continue
            if t['mode']=='inbox' and t['phase']!='indexing':
                if local_busy:
                    self.note(t,'等待上一条目录任务完成，下一轮继续')
                    continue
                local_busy=True
            if t['phase']=='deferred':retry_used=True
            if t['phase']=='queued':
                if borrowed and t['h']!=priority:
                    # Don't give a failed replacement's slot to another job
                    # before the paused original can reclaim it.
                    continue
                if not self.thunder.online() and t['assigned']:
                    self.note(t,'迅雷助手离线，等待恢复')
                    continue
                if active>=limit:
                    self.note(t,'低速已让位，排队等待重新下载' if t['rotation']=='moved' else '等待下载名额')
                    continue
            try:
                with gate:
                    # A switch can invalidate an earlier scheduler snapshot.
                    if not self.db.execute("SELECT 1 FROM tasks WHERE h=? AND phase=? AND error=''",(t['h'],t['phase'])).fetchone():continue
                    self.running_h=t['h']
                self.step_probes={}
                try:phase=self.step(t)
                finally:
                    self.step_probes=None
                if phase=='skipped':
                    self.note(t,'已有同番号普通版，普通文件不自动覆盖' if t['src']!='LTX' else '已有 LTX 或未开启覆盖，已跳过',level='skip')
                elif phase=='done':self.note(t,'处理完成',100)
                elif phase=='indexing' and t['phase']!='indexing':self.note(t,'等待 Emby 核对影片路径和大小')
                elif phase=='cleanup' and t['phase']!='cleanup':self.note(t,'等待清理下载副本')
                if phase!=t['phase']: self.db.execute('UPDATE tasks SET phase=? WHERE h=?',(phase,t['h']))
                if phase=='waiting' and t['phase']=='queued':
                    active+=1
                    self.thunder.worker_signal.set()
                    self.thunder.agent_signal.set()
                if phase in ('done','skipped'):self.progress.pop(t['h'],None)
                if t['phase']=='deferred':self.db.execute('DELETE FROM deferred WHERE h=?',(t['h'],))
            except WriterBusy:
                self.note(t,'等待当前视频完成顺序写入')
            except Deferred as e:
                prior=self.db.execute('SELECT attempt FROM deferred WHERE h=?',(t['h'],)).fetchone()
                attempt=1+(prior[0] if prior else 0)
                due=int(time.time())+min(21600,300*2**min(7,attempt-1))
                self.db.execute('INSERT OR REPLACE INTO deferred VALUES(?,?,?,?)',(t['h'],attempt,due,str(e)))
                self.db.execute("UPDATE tasks SET phase='deferred' WHERE h=?",(t['h'],))
                self.note(t,'等待重试：'+str(e),level='warn')
                self.last_scrape=t['code']+' · '+str(e)
            except Exception as e:
                reason=str(e) if isinstance(e,Stop) else type(e).__name__
                self.note(t,reason,level='error')
                self.db.execute('UPDATE tasks SET error=? WHERE h=?',(reason,t['h']))
                if t['phase']=='waiting':self.wake.set()
            finally:self.running_h=None
        if borrowed and active<limit:
            self.thunder.admissions(limit)

    def run(self):
        while True:
            with self.apply_lock:
                try:
                    self.finish_removals()
                    self.thunder.copy_local(seconds=20)
                    self.cycle()
                    self.start_artwork()
                except Exception as exc:self.note(dict(h='',code='后台调度'),type(exc).__name__,level='error')
                finally:
                    if self.thunder.publication_turn:
                        self.thunder.publication_turn=False
                        self.thunder.agent_signal.set()
            wait=int(env.get('POLL','15'))
            if env.get('WATCH_DIR') or env.get('WATCH_NORMAL_DIR'):wait=min(wait,max(1,self.next_scan-time.monotonic()))
            self.wake.wait(wait)
            self.wake.clear()

class API(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def setup(self):
        super().setup()
        self.connection.settimeout(10)
    def do_GET(self):
        if self.path not in ('/','/settings'):return self.send_error(404)
        data=(HOME/'panel.html').read_bytes()
        self.send_response(200)
        self.send_header('Content-Type','text/html; charset=utf-8')
        self.send_header('X-Bridge-Build',globals().get('BUILD','test'))
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if self.path=='/thunder':return self.server.app.thunder.handle(self)
        admin=self.path in ('/settings/delete-task','/settings/manual-link','/settings/yield','/settings/resolve-empty','/settings/keep-download','/settings/history','/settings/quarantine','/settings/preview','/settings/check-cookie','/settings/read','/settings/live','/settings/import-ltx','/settings/save','/settings/verify','/settings/retry','/settings/cancel','/settings/resubmit-ed2k','/settings/restart-copy','/settings/keep-both','/settings/discard')
        key=env.get('PANEL_KEY','') if admin else env['TOKEN']
        auth=self.headers.get('Authorization','')
        if admin:auth=unquote(auth)
        if not key or not hmac.compare_digest(auth.encode(),('Bearer '+key).encode()):
            return self.send_error(401)
        locked=False
        try:
            n=int(self.headers.get('Content-Length',0))
            if not 0<n<=32768: raise Stop('请求长度异常')
            p=json.loads(self.rfile.read(n))
            app=self.server.app
            if not isinstance(p,dict):raise Stop('需要对象参数')
            readonly=self.path in ('/settings/history','/settings/live','/settings/read','/settings/verify','/status','/tasks') or (
                self.path=='/settings/preview' and 'scan' not in p)
            if not readonly and self.path!='/settings/check-cookie':
                locked=app.control_lock.acquire(False)
                if not locked:raise Stop('正在执行其他操作，请重试')
                if key!=(env.get('PANEL_KEY','') if admin else env['TOKEN']):return self.send_error(401)
            if readonly:
                with app.reader() as (reader,cfg):
                    if self.path=='/settings/history':
                        result=[dict(x) for x in reader.db.execute('SELECT * FROM config_log ORDER BY id DESC LIMIT 500')]
                    elif self.path=='/settings/preview':result=reader.preview_mode(p)
                    elif self.path=='/settings/live':
                        result=panel.live(reader,cfg,p.get('h'),p.get('page',0),p.get('search',''),
                                          opened=p.get('opened'),show_all=p.get('showAll') is True,
                                          only_empty=p.get('onlyEmpty') is True,status=p.get('status','all'))
                    elif self.path=='/settings/read':result=panel.view(reader,cfg)
                    elif self.path=='/settings/verify':result=reader.verify_item(p['h'])
                    elif self.path=='/status':result=reader.status(code_of(p['code']),p.get('refresh') is True)
                    elif self.path=='/tasks' and p.get('view')=='failure-audit':result=Thunder.failure_summary(reader.db)
                    elif self.path=='/tasks' and p.get('view') in ('summary','queue'):
                        result=panel.queue_overview(reader,p.get('page',0) if p['view']=='queue' else None)
                    elif self.path=='/tasks' and (p.get('h') or 'code' in p):
                        if p.get('h'):
                            where,arg='tasks.h=?',p['h']
                        else:
                            # Same exclusion as submit(): failed tasks still block a new download.
                            where,arg="tasks.code=? AND tasks.phase NOT IN ('done','cancelled','skipped') ORDER BY tasks.rowid DESC LIMIT 1",code_of(p['code'])
                        result=panel.paired_task(reader,where,arg)
                    else:result=[dict(x) for x in reader.db.execute('SELECT * FROM tasks ORDER BY rowid DESC LIMIT 100')]
            elif self.path=='/settings/preview':
                if not app.apply_lock.acquire(False):raise Stop('正在处理任务，请稍后再试')
                try:
                    result=app.preview_mode(p)
                    if result['changed']:
                        panel.audit(app,'Emby 库 '+result['id']+' 入库预览：'+('关闭 → 开启' if result['scan'] else '开启 → 关闭')+' · 已回读确认')
                except Exception as exc:
                    panel.audit(app,'Emby 入库预览变更未确认 · '+type(exc).__name__)
                    raise
                finally:app.apply_lock.release()
            elif self.path=='/settings/check-cookie':
                result=app.check_cookie(p.get('value',env.get('JAVDB_COOKIE','')),p.get('manual') is True)
            elif self.path=='/settings/delete-task':
                if not app.apply_lock.acquire(timeout=1):raise Stop('后台正在处理文件，请稍后重试')
                try:result=app.remove_task(p)
                finally:app.apply_lock.release()
            elif self.path=='/settings/yield':
                if not isinstance(p.get('h'),str) or not isinstance(p.get('tid'),str):raise Stop('任务标识无效')
                if not app.apply_lock.acquire(False):raise Stop('任务处理中，请稍后再试')
                try:result=app.thunder.manual_yield(p['h'],p['tid'],Stop)
                finally:app.apply_lock.release()
            elif self.path=='/settings/import-ltx':
                if not app.apply_lock.acquire(False):raise Stop('正在处理，请稍后再试')
                try:
                    ids=p.get('hs') or [p['h']]
                    if not isinstance(ids,list) or len(ids)>20 or len(set(ids))!=len(ids):raise Stop('任务列表无效')
                    for h in ids:
                        row=app.db.execute("SELECT * FROM tasks WHERE h=? AND mode='inbox' AND phase='skipped'",(h,)).fetchone()
                        if not row:raise Stop('只允许重新处理已跳过的目录任务')
                        if app.normal_inbox(h):raise Stop('普通版目录不能按 LTX 导入')
                        app.local_file(row)
                    result=dict(retried=sum(app.recheck(h,True) for h in ids))
                    if not result['retried']:raise Stop('同番号任务正在处理')
                    app.wake.set()
                finally:app.apply_lock.release()
            elif self.path=='/settings/save':
                try:
                    danger={'WATCH_LTX','LTX_REPLACE'}
                    changes=p.get('changes',{})
                    if isinstance(changes,dict) and any(changes.get(k)=='yes' and env.get(k)!='yes'
                            and k not in (p.get('confirmed') if isinstance(p.get('confirmed'),list) else []) for k in danger):
                        raise Stop('请在新版面板中明确确认覆盖或清理策略')
                    result=panel.update(self.server,p,env,Stop)
                except Exception as exc:
                    panel.audit(app,'保存未确认 · '+type(exc).__name__)
                    raise
            elif self.path=='/add':
                result=app.enqueue(p)
                if result.get('phase')=='queued':
                    result['replaceTid']=''
                    app.wake.set()
                if not result.get('pausing'):print('bridge /add', 'ed2k' if p.get('ed2k') else 'magnet',
                      str(result.get('h',''))[:10],result.get('phase','conflict'),flush=True)
            elif self.path in ('/cancel','/settings/cancel'):
                if not app.apply_lock.acquire(False):raise Stop('任务正在处理，请稍后取消')
                try:
                    h=p['h']
                    task=app.db.execute("SELECT * FROM tasks WHERE h=? AND ((error!='' AND phase IN ('queued','waiting','local')) OR phase='deferred')",(h,)).fetchone()
                    if task:
                        if (app.target(task)/'.bridge').is_file() and (app.target(task)/'.bridge').read_text()==h:
                            raise Stop('影片已发布，请重试完成入库，不能直接取消')
                        if task['mode']=='inbox':app.recover_move(task)
                        if self.path=='/settings/cancel' and app.db.execute('SELECT 1 FROM partials WHERE h=?',(h,)).fetchone():
                            try:app.discard_part(task)
                            except (OSError,Stop,requests.RequestException) as exc:
                                app.note(task,'无法确认断点安全，保留待核对：'+type(exc).__name__,level='warn')
                        # A late creation receipt can clear the error while a cancellation
                        # is being prepared. Never cancel the newly recovered download.
                        with app.thunder.lock:
                            if not app.db.execute("UPDATE tasks SET phase='cancelled' WHERE h=? AND phase=? AND error=?",
                                                  (h,task['phase'],task['error'])).rowcount:
                                raise Stop('任务状态已变化，请刷新后核对')
                        app.db.execute('DELETE FROM deferred WHERE h=?',(h,))
                        app.progress.pop(h,None)
                    result={'cancelled':int(task is not None)}
                finally:app.apply_lock.release()
            elif self.path in ('/settings/keep-download','/settings/quarantine','/settings/restart-copy','/settings/keep-both','/settings/discard'):
                if not app.apply_lock.acquire(False):raise Stop('正在处理，请稍后重试')
                try:
                    h=p['h']
                    task=app.db.execute('SELECT * FROM tasks WHERE h=?',(h,)).fetchone()
                    if not task:raise Stop('任务不存在')
                    if self.path=='/settings/keep-download':
                        if task['mode']=='inbox' or task['phase']!='cleanup' or not task['error']:
                            raise Stop('仅适用于收录后清理失败的下载任务')
                        if not app.verify_item(h)['indexed']:raise Stop('无法确认收录，保留任务')
                        app.db.execute("UPDATE tasks SET phase='done',error='' WHERE h=?",(h,))
                        app.note(task,'已确认收录，按用户选择保留任务及所有下载文件',100)
                        app.progress.pop(h,None)
                    elif self.path=='/settings/quarantine':
                        app.quarantine_part(task)
                        app.db.execute("UPDATE tasks SET error='' WHERE h=?",(h,))
                    elif self.path=='/settings/keep-both':
                        if task['mode']!='inbox' or task['phase']!='skipped' or app.replacement(h):
                            raise Stop('仅支持已跳过且未覆盖的目录任务')
                        app.local_file(task)
                        if not app.recheck(h):raise Stop('同番号任务未结束')
                        app.db.execute('INSERT OR IGNORE INTO keep_both VALUES(?)',(h,))
                        app.db.execute('DELETE FROM coexist WHERE h=?',(h,))
                    elif self.path=='/settings/discard':
                        if task['phase']!='cancelled':raise Stop('仅清理已取消任务')
                        app.discard_part(task)
                    else:
                        if task['phase'] not in ('waiting','local','queued') or not task['error']:
                            raise Stop('任务状态已变化')
                        app.discard_part(task)
                        app.db.execute("UPDATE tasks SET error='' WHERE h=?",(h,))
                    result={'retried':1}
                    app.wake.set()
                finally:app.apply_lock.release()
            elif self.path=='/settings/manual-link':result=app.manual_link(p)
            elif self.path=='/settings/resolve-empty':result=app.resolve_empty(p)
            elif self.path=='/settings/resubmit-ed2k':
                if not app.apply_lock.acquire(False):raise Stop('任务正在处理，请稍后再试')
                try:
                    result={'retried':app.thunder.resubmit_ed2k(p['h'],p['tid'])}
                    if result['retried']:app.progress.pop(p['h'],None)
                finally:app.apply_lock.release()
            elif self.path=='/settings/retry' and 'emptyId' in p:
                if not app.apply_lock.acquire(False):raise Stop('任务正在处理，请稍后再试')
                try:
                    if not app.thunder.retry_empty(p['h'],p['emptyId']):
                        raise Stop('任务状态已变化或目录有残留数据，未重新下载，请刷新核对')
                    app.progress.pop(p['h'],None)
                    result={'retried':1}
                finally:app.apply_lock.release()
            elif self.path in ('/retry','/settings/retry'):
                app.db.execute("DELETE FROM index_wait WHERE h=? AND EXISTS(SELECT 1 FROM tasks WHERE h=? AND error!='')",(p['h'],p['h']))
                app.db.execute("UPDATE deferred SET due=0 WHERE h=?",(p['h'],))
                requeued=False
                if self.path=='/settings/retry' and app.db.execute('SELECT 1 FROM tasks WHERE h=? AND error LIKE ?', (p['h'],'错误：未找到唯一可回传%')).fetchone():
                    if not app.apply_lock.acquire(False):raise Stop('正在处理，请稍后再试')
                    try:requeued=app.thunder.retry_variants(p['h'])
                    finally:app.apply_lock.release()
                with app.thunder.lock:
                    if not requeued:requeued=self.path=='/settings/retry' and app.thunder.requeue_empty_magnet(p['h'])
                if not requeued:app.thunder.retry(p['h'])
                if requeued:
                    result={'retried':1}
                    app.progress.pop(p['h'],None)
                elif self.path=='/settings/retry' and app.db.execute("SELECT 1 FROM tasks WHERE h=? AND phase='skipped'",(p['h'],)).fetchone():
                    if not app.apply_lock.acquire(False):raise Stop('正在处理，请稍后再试')
                    try:
                        if not app.recheck(p['h']):raise Stop('同番号任务正在进行')
                        result={'retried':1}
                    finally:app.apply_lock.release()
                else:result={'retried':app.db.execute("UPDATE tasks SET error='' WHERE h=? AND (error!='' OR phase='deferred') AND phase!='cancelled'",(p['h'],)).rowcount}
            else: return self.send_error(404)
            if self.path.endswith('/retry'):app.wake.set()
            status=200
        except Exception as e:
            status=400
            if self.path=='/add':
                reason=str(e) if isinstance(e,Stop) else ''
                safe={'正在处理文件，请稍后重试','正在执行其他操作，请重试','正在核对其他暂停操作',
                      '未确认暂停，旧任务已保留','暂停控制器离线，请先在迅雷暂停旧任务',
                      '此链接已在任务列表中','选择的是同一个下载资源，请选另一条链接',
                      '该资源之前已经换掉，请选择其他链接','任务或版本已变化，请刷新后选择同版本链接'}
                print('bridge /add rejected',type(e).__name__,reason if reason in safe else '',flush=True)
            result={'error':str(e) if isinstance(e,Stop) else type(e).__name__}
        finally:
            if locked:app.control_lock.release()
        data=json.dumps(result).encode()
        self.send_response(status)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)

if __name__=='__main__':
    if sys.argv[1:]==['--render-page']:
        code,page=json.load(sys.stdin)
        attempts=[]
        allow_text=env.get('BRIDGE_TEXT_FALLBACK')=='yes'
        result=render_page(Path.cwd(),code_of(code),page,attempts,allow_text)
        for source in attempts:print('cover:'+source)
        sys.exit(0 if result else (3 if result is None else 1))
    if len(env['TOKEN'])<32 or not all(env[k] for k in ('EMBY','EMBY_KEY','EMBY_LIBRARY')):
        sys.exit('请填写独立密钥和配置')
    BUILD=hashlib.sha256(b''.join((HOME/n).read_bytes() for n in ('bridge.py','panel.py','panel.html','preview_mode.py','thunder.py'))).hexdigest()
    app=Bridge()
    server=PanelServer((env.get('BIND','127.0.0.1'),int(env.get('PORT','8765'))),API)
    server.app=app
    Thread(target=server.app.run,daemon=True).start()
    while True:
        server.handle_request()
        if hasattr(server,'next_listener'):
            server.server_close()
            server=server.next_listener
