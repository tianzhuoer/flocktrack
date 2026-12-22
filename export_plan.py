"""Plan local JPG exports and publish a complete, new batch directory."""
from collections import Counter
from datetime import datetime
from pathlib import Path
import os
import shutil
import tempfile
import time
from threading import Lock
from uuid import uuid4

from PIL import Image
from visual_agent import AREA_LIMIT

_lock = Lock()
_plans = {}
_lifetime = 900


def clean(text):
    return ''.join(ch for ch in str(text or '').strip() if ch not in '\\/:*?"<>|' and ord(ch)>=32).strip(' .')[:80]


def make_plan(items, files, store, options):
    if not items:
        raise ValueError('没有可以导出的截图')
    root = Path(options.get('dest') or os.environ.get('FLOCK_EXPORT_DIR',Path.home()/'Pictures/鸟群截取导出')).expanduser().resolve()
    if root.exists() and not root.is_dir():
        raise ValueError('导出位置不是文件夹')
    prefix = options.get('prefix','')
    if clean(prefix)!=prefix:
        raise ValueError('请使用不含路径分隔符或特殊字符的前缀，最多 80 字')
    naming = options.get('naming','species')
    counts = Counter()
    entries = []
    seen = set()
    for item in items:
        target = item['target']
        if type(target) is not int or target<1:
            raise ValueError('无效目标编号')
        if 'rect' in item:
            frame=item['frame']
            x,y,w,h=item['rect']
            if not all(type(v) is int for v in (frame,x,y,w,h)) or min(x,y)<0 or min(w,h)<1 or w*h>AREA_LIMIT:
                raise ValueError('手工框无效，请重新标记')
            box=(x,y,x+w,y+h)
        else:
            record=store.export(item['key'])
            if not record:
                raise ValueError('找不到本批次的截图，请检查标记')
            frame,box,_=record
        if not 0<=frame<len(files):
            raise ValueError('照片序号无效')
        source=files[frame]
        stat=source.stat()
        counts[target]+=1
        stem=source.stem
        label=clean(item.get('species'))
        base={'original':stem,'species':stem+'_'+label if label else stem,
              'target':f'目标{target:02d}_{stem}','sequence':f'{counts[target]:04d}'}[naming]
        name=(prefix+'_' if prefix else '')+base+'.jpg'
        relative=Path(f'目标{target:02d}')/name
        if len(os.fsencode(name))>255:
            raise ValueError('文件名过长，请缩短前缀或改用序号')
        if str(relative).casefold() in seen:
            raise ValueError('文件名重复，请改用序号命名')
        seen.add(str(relative).casefold())
        entries.append((source,stat.st_size,stat.st_mtime_ns,tuple(box),relative))
    return dict(root=root,entries=entries,counts=dict(counts),naming=naming,prefix=prefix)


def publish(plan, final, read):
    root=plan['root']
    root.mkdir(parents=True,exist_ok=True)
    if final.exists():
        raise ValueError('该导出目录已存在，请重新预览')
    staging=Path(tempfile.mkdtemp(prefix='.正在导出-',dir=root))
    try:
        for source,size,mtime,(l,t,r,b),relative in plan['entries']:
            stat=source.stat()
            if (stat.st_size,stat.st_mtime_ns)!=(size,mtime):
                raise ValueError(f'{source.name} 已变化，请重新预览')
            dest=staging/relative
            dest.parent.mkdir(exist_ok=True)
            rgb=read(source)
            if not (0<=l<r<=rgb.shape[1] and 0<=t<b<=rgb.shape[0]):
                raise ValueError(f'{source.name} 的裁剪框超出照片范围')
            with dest.open('xb') as stream:
                Image.fromarray(rgb[t:b,l:r]).save(stream,format='JPEG',quality=95)
            del rgb
        staging.rename(final)
        return dict(path=str(final),count=len(plan['entries']),targets=plan['counts'])
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def output_path(root):
    return root/(datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid4().hex[:8])


def chat_export(job, selections, files, store, read):
    owner=(job['tab'],job['chat'])
    now=time.monotonic()
    with _lock:
        for key in list(_plans):
            if _plans[key]['expires']<=now:
                del _plans[key]
        if job['action']=='preview':
            _plans.pop(owner,None)
            scope=job['scope']
            options=job
        else:
            saved=_plans.get(owner)
            if not saved or saved['code']!=job['code']:
                raise ValueError('预览已失效、已使用或不属于这个窗口和对话，请重新预览')
            if job['action']=='cancel':
                del _plans[owner]
                return dict(cancelled=True)
            scope=saved['scope']
            options=saved['options']
        items=selections[scope]
        plan=make_plan(items,files,store,options)
        identity=(store.batch,job['target'],plan)
        if job['action']=='preview':
            final=output_path(plan['root'])
            code=uuid4().hex[:12]
            _plans[owner]=dict(code=code,expires=now+_lifetime,scope=scope,options=options,
                               identity=identity,final=final)
            return dict(preview=code,scope=scope,path=str(final),count=len(items),targets=plan['counts'],
                        naming=plan['naming'],prefix=plan['prefix'],expiresIn=_lifetime,
                        examples=[str(row[-1]) for row in plan['entries'][:3]])
        if saved['identity']!=identity:
            raise ValueError('目标、照片或截图内容已有变化，请重新预览')
        del _plans[owner]
    return publish(plan,saved['final'],read)
