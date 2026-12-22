"""Local-only, short-lived views of open FlockTrack tabs for Orca."""
import fcntl
from datetime import date, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
from threading import Lock
from uuid import uuid4

ROOT = Path(os.environ.get('FLOCK_RUNTIME_DIR', Path.home()/'Library/Caches/FlockTrack/live'))
SERVER = uuid4().hex[:10]
LOCK = Lock()
TTL = 90
_export_jobs = {}


def take_export(ticket, batch):
    with LOCK:
        job = _export_jobs.pop(ticket, None)
    if not job or job['batch']!=batch or job['expires']<time.time():
        raise ValueError('导出请求已过期，请重新预览')
    return job


def write(path, data):
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=ROOT, mode='w', delete=False) as tmp:
        json.dump(data, tmp, ensure_ascii=False)
    os.replace(tmp.name, path)


def session_key():
    sid = os.getenv('ORCA_AGENT_SESSION_ID')
    return hashlib.sha256(sid.encode()).hexdigest() if sid else None


def register(url, folder):
    write(ROOT/f'{SERVER}.server', dict(id=SERVER, pid=os.getpid(), url=url,
          folder=str(folder or ''), owner=session_key()))


def unregister():
    for path in ROOT.glob(f'{SERVER}.*'):
        path.unlink(missing_ok=True)


def configure(app):
    from flask import request, jsonify, g

    @app.post('/live-status')
    def publish():
        if (request.host.split(':')[0] not in ('127.0.0.1', 'localhost')
                or request.headers.get('Origin') != request.host_url.rstrip('/')
                or not request.is_json or not request.content_length or request.content_length > 16384):
            return '', 403
        data = request.get_json()
        if (not isinstance(data, dict) or not isinstance(data.get('tab'), str)
                or not re.fullmatch('[a-f0-9]{12}', data['tab'])):
            return '', 400
        tab = data['tab']
        path = ROOT/f'{SERVER}.{tab}.view'
        command_path = path.with_suffix('.cmd')
        with LOCK:
            if data.get('closed'):
                path.unlink(missing_ok=True)
                return jsonify(ok=True)
            if not data.get('poll'):
                fields = ('visible','selected','target','species','total','starred','filtered',
                          'date','rating','mode','agent','model','tracking','processing',
                          'remaining','counts','review','found','dirty','conflict','busy')
                view = {k:data.get(k) for k in fields}
                view.update(id=tab, folder=str(g.workspace.folder or ''), total=len(g.workspace.files),
                            batch=g.workspace.store.batch, updated=time.time())
                receipt=data.get('receipt')
                if isinstance(receipt,dict):
                    indices=receipt.pop('indices',[])
                    receipt['names']=[g.workspace.files[i].name for i in indices[:100]
                                      if type(i) is int and 0<=i<len(g.workspace.files)]
                    for item in receipt.get('reviews',[]):
                        i=item.pop('frame')
                        photo=g.workspace.files[i]
                        stamp=g.workspace.times[photo]
                        item.update(name=photo.name,position=i+1,capturedAt=stamp.isoformat() if stamp else None)
                    view['receipt']=receipt
                else:
                    view['receipt']=read(path).get('receipt')
                write(path,view)
            cmd=read(command_path)
            if cmd and cmd['expires']>time.time() and cmd['batch']==g.workspace.store.batch:
                command_path.unlink(missing_ok=True)
                if cmd.get('exportJob'):
                    for key in list(_export_jobs):
                        if _export_jobs[key]['expires']<time.time():
                            del _export_jobs[key]
                    job=cmd.pop('exportJob')
                    job.update(tab=tab,batch=cmd['batch'],target=cmd['target'],expires=time.time()+30)
                    _export_jobs[cmd['ticket']]=job
                    cmd['exportAction']=job['action']
                return jsonify(ok=True, command=cmd)
        return jsonify(ok=True)


def read(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def discover():
    rows=[]
    for path in sorted(ROOT.glob('*.server')):
        server=read(path)
        if not server or not re.fullmatch('[a-f0-9]{10}', path.stem):
            continue
        try:
            os.kill(server['pid'],0)
        except ProcessLookupError:
            for old in ROOT.glob(path.stem+'.*'):
                old.unlink(missing_ok=True)
            continue
        owner=server.pop('owner',None)
        server['sameChat']=bool(owner and owner==session_key())
        tabs=[]
        for file in ROOT.glob(path.stem+'.*.view'):
            view=read(file)
            if view and time.time()-view['updated'] < TTL:
                view.pop('receipt',None)
                tabs.append(dict(server, **view, serverId=path.stem, live=True))
        rows.extend(tabs or [dict(server,live=False)])
    return rows


def query(args, parser):
    sid=session_key()
    binding=ROOT/f'chat-{sid}.binding' if sid else None
    if args.bind or args.unbind:
        if not binding:
            parser.error('请在 Orca 对话中绑定窗口，终端可用 --status 窗口编号')
    if args.unbind:
        binding.unlink(missing_ok=True)
        return {'unbound':True}
    rows=discover()
    bound=read(binding).get('id') if binding else None
    if args.list:
        return {'bound':bound,'windows':rows}
    key=args.bind or args.status or args.window or bound
    if key:
        choices=[r for r in rows if r['id']==key and r['live']]
    else:
        own=[r for r in rows if r['sameChat']]
        choices=[r for r in (own or rows) if r['live']]
    if len(choices)!=1:
        parser.error('未找到唯一可用窗口，请运行 flocktrack --list 查看。绑定失效时请重新绑定或 --unbind')
    row=choices[0]
    if args.bind:
        write(binding,{'id':row['id']})
    return row


def navigate(args, parser):
    """Serialize requests per tab and wait for that page to confirm the actual selection."""
    if (args.reviews or args.review is not None) and (args.clear or args.date or args.stars or args.matches):
        parser.error('复核使用当前目标的完整清单，请单独运行')
    if args.review is not None and not args.review:
        parser.error('请指定待复核序号、方向或文件名')
    day=args.date
    if day in ('today','yesterday'):
        day=(date.today()-timedelta(days=int(day=='yesterday'))).isoformat()
    if day not in (None,'all','unknown'):
        try:
            day=date.fromisoformat(day).isoformat()
        except ValueError:
            parser.error('日期请用 YYYY-MM-DD、today、yesterday、unknown 或 all')
    if args.stars is not None and not re.fullmatch('all|[0-5]|=[1-5]',args.stars):
        parser.error('星级请用 all、0 至 5 或 =1 至 =5')
    if args.nth is not None and args.nth<1:
        parser.error('照片序号从 1 开始')
    if args.offset<0 or (args.offset and not (args.matches or args.reviews)):
        parser.error('--offset 需与 --matches 或 --reviews 一起使用，且不能为负数')
    if args.photo is not None and (not args.photo or Path(args.photo).name!=args.photo):
        parser.error('请使用当前目录中的照片文件名')
    row=query(args,parser)
    if not row['total']:
        parser.error('该窗口尚未加载照片')
    path=ROOT/f"{row['serverId']}.{row['id']}.view"
    export_job=None
    if args.export or args.confirm_export is not None or args.cancel_export is not None:
        action='preview' if args.export else 'confirm' if args.confirm_export is not None else 'cancel'
        export_job=dict(action=action,chat=session_key(),scope=args.export,
                        code=args.confirm_export or args.cancel_export,
                        dest=str(args.dest.expanduser().resolve()) if args.dest else None,
                        naming=args.naming or 'species',prefix=args.prefix or '')
    ticket=uuid4().hex
    cmd=path.with_suffix('.cmd')
    with path.with_suffix('.lock').open('a') as guard:
        try:
            fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error('该窗口正在执行另一条浏览指令')
        write(cmd,dict(ticket=ticket,exportJob=export_job,batch=row['batch'],expires=time.time()+8,
                       day=day,stars=args.stars,clear=args.clear,photo=args.photo,
                       nth=args.nth,step=int(args.next)-int(args.prev),
                       reviews=args.reviews,review=args.review,target=row['target'],
                       matches=args.matches,offset=args.offset))
        try:
            pickup=time.monotonic()+8
            deadline=pickup+(3600 if args.confirm_export else 30 if export_job else 10)
            while time.monotonic()<deadline:
                if args.confirm_export and time.monotonic()>pickup and not cmd.exists():
                    try:
                        os.kill(row['pid'],0)
                    except ProcessLookupError:
                        parser.error('工作区服务已停止，请核对预览目录再决定是否重新导出')
                view=read(path)
                if view.get('batch')!=row['batch']:
                    parser.error('窗口已关闭或切换了目录，请重新查询')
                receipt=view.pop('receipt',None) or {}
                if receipt.get('ticket')==ticket:
                    if receipt.get('error'):
                        parser.error(receipt['error'])
                    if export_job:
                        return dict(window=row['id'],target=row['target'],**receipt['exportResult'])
                    if args.reviews:
                        view.update(reviews=receipt['reviews'],offset=args.offset)
                    if args.matches:
                        view.update(matches=receipt['names'],offset=args.offset)
                    return view
                if cmd.exists() and time.monotonic()>pickup:
                    break
                time.sleep(.5 if args.confirm_export else .1)
            parser.error('窗口未及时确认，请将页面切回前台并用 --status 核对当前状态')
        finally:
            cmd.unlink(missing_ok=True)
