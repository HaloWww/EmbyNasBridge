"""Use Emby's existing scheduled extractor. Read-only unless a mode is specified."""
import argparse
import json
import sys
from pathlib import Path
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler

FLAG = 'ExtractChapterImagesDuringLibraryScan'


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def has_schedule(tasks):
    task=[t for t in tasks if t.get('Key')=='RefreshChapterImages']
    return len(task)==1 and any(t.get('Type') in ('DailyTrigger','WeeklyTrigger','IntervalTrigger')
        and t.get('Enabled',True) for t in task[0].get('Triggers') or [])


def configure(api, target, mode, expected):
    def read():
        matches = [v for v in api('Library/VirtualFolders')
                   if target in (v.get('Locations') or [])]
        if len(matches) != 1:
            raise ValueError('需要唯一匹配的入库根目录')
        v = matches[0]
        if not expected.isdecimal() or str(v['ItemId']) != expected:
            raise ValueError('媒体库 ID 不符')
        opts = v['LibraryOptions']
        if opts.get('EnableChapterImageExtraction') is not True or type(opts.get(FLAG)) is not bool:
            raise ValueError('预览提取未启用或版本不兼容')
        return opts

    old = read()
    if mode not in ('check','scan','scheduled'):raise ValueError('未知预览模式')
    if mode == 'check':return old[FLAG], False
    tasks=api('ScheduledTasks')
    if mode=='scheduled' and not has_schedule(tasks):
        raise ValueError('缺少有效的定时预览任务，未关闭入库生成')
    if old[FLAG] == (mode == 'scan'):return old[FLAG], False
    if any(t.get('State') != 'Idle' for t in tasks
           if t.get('Key') in ('RefreshChapterImages', 'RefreshLibrary')):
        raise ValueError('媒体库扫描或预览任务正在运行，请稍后再试')
    if read() != old:
        raise ValueError('设置发生变化，未提交')
    updated = dict(old, **{FLAG: mode == 'scan'})
    api('Library/VirtualFolders/LibraryOptions', {'Id': expected, 'LibraryOptions': updated})
    if read() != updated:
        raise ValueError('提交后回读不一致，请检查 Emby 设置，不要重复提交')
    return updated[FLAG], True


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('library_id')
    p.add_argument('mode', nargs='?', default='check', choices=['check', 'scheduled', 'scan'])
    folder=Path(__file__).resolve().parent
    if folder.name=='web-v04':folder=folder.parent
    p.add_argument('--config', type=Path, default=folder.parent/'state'/'panel.json')
    args = p.parse_args()
    cfg = json.loads(args.config.read_text(encoding='utf8'))
    opener = build_opener(ProxyHandler({}), NoRedirect())

    def api(endpoint, data=None):
        req = Request(cfg['EMBY'].rstrip('/')+'/'+endpoint,
                      data=None if data is None else json.dumps(data).encode(),
                      headers={'X-Emby-Token': cfg['EMBY_KEY'], 'Content-Type': 'application/json'})
        with opener.open(req, timeout=12) as response:
            if data is None:
                return json.load(response)
            if response.status not in (200, 204):
                raise ValueError('提交未确认')

    scan, changed = configure(api, cfg['EMBY_LIBRARY'].rstrip('/'), args.mode, args.library_id)
    print(args.library_id, '扫描时生成' if scan else '仅计划任务生成', '已修改并回读' if changed else '无写入')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        sys.exit('未确认成功：' + (str(exc) if type(exc) is ValueError else type(exc).__name__))
