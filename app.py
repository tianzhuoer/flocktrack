from pathlib import Path
import os
import io
import export_plan
from uuid import uuid4
from datetime import datetime, timedelta
from PIL import Image, ImageOps
from functools import lru_cache
from dataclasses import dataclass
from threading import Lock
from werkzeug.local import LocalProxy
from flask import g, Flask, request, jsonify, send_file
from tracking import Anchor, read as read_jpeg, gray, birds, environment_transform
from head_template import finish_visual, match_head, place_candidate, public_candidate, tracking_box
from raw_input import capture_time, RAW_TYPES, render

import live_status

app = Flask(__name__)
live_status.configure(app)
folder = os.environ.get('FLOCK_RAW_DIR')
from storage import BatchStore
from rating import read_rating
from visual_agent import (
    AREA_LIMIT, review, AgentUnavailable, describe, save_choice, choice, anchor_mark, judge,
    seek_outside, ask_batch)
WINDOW_SECONDS = 30


def read(path):
    return read_jpeg(io.BytesIO(render(path)))


def outside_window(anchor, candidate):
    return abs(candidate - anchor) > timedelta(seconds=WINDOW_SECONDS)


@dataclass
class Workspace:
    folder: Path | None
    times: dict
    files: list
    store: BatchStore


def open_workspace(path):
    path = path.resolve() if path is not None else None
    stamps = {p: capture_time(p) for p in (path.iterdir() if path is not None else ())
              if p.is_file() and p.suffix.lower() in RAW_TYPES}
    photos = sorted(stamps, key=lambda p: (stamps[p] or datetime.max, p.name))
    state = Path(os.environ.get('FLOCK_STATE_DIR', Path.home()/'Library/Application Support/Flock Crop'))
    return Workspace(path, stamps, photos, BatchStore(state, path, photos))


initial = open_workspace(Path(folder).expanduser() if folder else None)
workspaces = {}
picker_lock = Lock()
# Bind each request to its own folder, including requests from older tabs.
files = LocalProxy(lambda: g.workspace.files)
times = LocalProxy(lambda: g.workspace.times)
store = LocalProxy(lambda: g.workspace.store)


@app.before_request
def bind_workspace():
    key = request.args.get('workspace')
    g.workspace = initial if key is None else workspaces.get(key)
    if g.workspace is None:
        return jsonify(error='文件夹会话已失效，请重新打开工具'), 404


@app.post('/choose-folder')
def switch_folder():
    from launcher import choose_folder
    from subprocess import CalledProcessError
    if (request.headers.get('Origin') != request.host_url.rstrip('/')
            or request.host.split(':')[0] not in ('localhost', '127.0.0.1')
            or not request.is_json):
        return jsonify(error='请从本机页面选择文件夹'), 403
    if not picker_lock.acquire(blocking=False):
        return jsonify(error='已有文件夹选择窗口打开'), 409
    try:
        selected = choose_folder()
        if selected is None:
            return jsonify(cancelled=True)
        workspace = open_workspace(selected)
        if not workspace.files:
            return jsonify(error='所选文件夹里没有 ARW、CR2 或 CR3，请重新选择。'), 400
        key = workspace.store.batch
        workspaces[key] = workspace
        return jsonify(workspace=key)
    except (OSError, CalledProcessError, ValueError) as exc:
        return jsonify(error=f'无法打开文件夹：{exc}'), 400
    finally:
        picker_lock.release()


@app.route('/session', methods=['GET','PUT'])
def session():
    if request.method == 'GET':
        return jsonify(**store.load(), folder=str(g.workspace.folder or ''), areaLimit=AREA_LIMIT),200,{'Cache-Control':'no-store'}
    if g.workspace.folder is None:
        return jsonify(error='请先选择文件夹'), 400
    data=request.get_json()
    if not isinstance(data,dict) or not isinstance(data.get('state'),dict):
        return jsonify(error='无效进度'),400
    if data.get('batch')!=store.batch or not store.save(data.get('version'),data['state']):
        return jsonify(error='另一个页面已更新进度，请刷新后继续'),409
    return jsonify(version=data['version']+1)

@app.get('/favicon.ico')
def favicon():
    if (Path(app.static_folder)/'favicon.ico').is_file():
        return app.send_static_file('favicon.ico')
    return '', 204


@app.get('/')
def home():
    response = app.send_static_file('index.html')
    response.headers['Cache-Control'] = 'no-store'
    return response

@app.after_request
def static_uncached(response):
    if request.path.startswith('/static/'):
        response.headers['Cache-Control'] = 'no-store'
    return response

@app.route('/vision', methods=['GET','PUT'])
def vision():
    try:
        if request.method == 'GET':
            return jsonify(describe(request.args.get('host')))
        data = request.get_json(silent=True) or {}
        return jsonify(save_choice(data.get('host') or request.args.get('host'), data.get('agent'), data.get('model')))
    except AgentUnavailable as e:
        return jsonify(error=str(e)), 503

@app.get('/frames')
def frames():
    if request.args.get('metadata') == '1':
        return jsonify([{'name':p.name,'capturedAt':times[p].isoformat() if times[p] else None,
                         'rating':read_rating(p)} for p in files]),200,{'X-Window-Seconds':str(WINDOW_SECONDS)}
    return jsonify([p.name for p in files])

@app.get('/photo/<int:i>')
def photo(i):
    if i>=len(files): return '',404
    return send_file(io.BytesIO(render(files[i])),mimetype='image/jpeg',download_name=files[i].stem+'.jpg')

@lru_cache(maxsize=400)
def thumb_bytes(path, batch):
    with Image.open(io.BytesIO(render(path))) as image:
        image.draft('RGB',(240,160))
        preview=ImageOps.exif_transpose(image)
        preview.thumbnail((180,120))
        buf=io.BytesIO()
        preview.convert('RGB').save(buf,format='JPEG',quality=78)
        return buf.getvalue()

@app.get('/thumb/<int:i>')
def thumb(i):
    if i>=len(files): return '',404
    return send_file(io.BytesIO(thumb_bytes(files[i], store.batch)),mimetype='image/jpeg')

@app.post('/analyze')
def analyze():
    data=request.get_json()
    try:
        i=int(data['frame'])
        if not 0<=i<len(files): raise ValueError('无效照片')
        rgb=read(files[i])
        x,y,w,h=map(int,data['rect'])
        if min(x,y)<0 or min(w,h)<1 or w*h>AREA_LIMIT or x+w>rgb.shape[1] or y+h>rgb.shape[0]:
            raise ValueError('关注区大小或位置无效')
        if data.get('action') == 'manual-export':
            key=uuid4().hex
            store.add_export(key,i,[x,y,x+w,y+h],False)
            return jsonify(download='/export/'+key)
        seat=data.get('seat')
        if seat is not None and not (len(seat)==2 and 0<=seat[0]<w and 0<=seat[1]<h):
            raise ValueError('目标鸭必须在框内')
        if data.get('templateOnly') is True and not data.get('previewOnly'):
            if seat is None:
                raise ValueError('请先标记要做纯模板匹配的目标鸭')
            if 'nexts' in data or 'next' in data:
                return template_only(data, i, rgb, [x, y, w, h], seat)
        if data.get('nexts') is not None:
            return visual_batch(data, i, rgb, [x, y, w, h], seat)
        if 'next' not in data:
            pts,_=birds(gray(rgb[y:y+h,x:x+w]))
            return jsonify(points=pts.tolist())
        j=int(data['next'])
        if not 0<=j<len(files): raise ValueError('无效照片')
        anchor_time, candidate_time = times[files[i]], times[files[j]]
        if anchor_time is None or candidate_time is None:
            return jsonify(error=f'缺少 EXIF 拍摄时间，无法核对 {WINDOW_SECONDS} 秒范围'),400
        if outside_window(anchor_time, candidate_time):
            stopped=dict(status='不再连续',reason=f'与手工锚点相隔超过 {WINDOW_SECONDS} 秒')
            if 'headTemplate' in data:
                stopped=finish_visual(stopped, data, '', '', 'single', [j], None)
            return jsonify(stopped)
        a=Anchor(rgb,[x,y,w,h],seat=seat,points=data.get('points'))
        current=read(files[j])
        result=a.track(current)
        if result['status']=='模糊':
            result.update(seat=None, present=None)
            return jsonify(finish_visual(result,data,'','','single',[j]))
        if seat is not None and data.get('visualAgent') is True and not data.get('previewOnly'):
            if 'matrix' not in result:
                estimate=environment_transform(a.environment,gray(current))
                if estimate is not None:
                    estimate[:,2]+=estimate[:,:2] @ [x,y]
                    result['matrix']=estimate.tolist()
            use_template=data.get('headTemplate') is True
            candidate=None
            if use_template:
                template_rgb, template_box = rgb, (x, y, x+w, y+h)
                template_seat = (x+seat[0], y+seat[1])
                direction = 1 if j >= i else -1
                for k in range(i+direction, j, direction):
                    if times[files[k]] is None or outside_window(anchor_time, times[files[k]]):
                        template_seat = None
                        break
                    intermediate = read(files[k])
                    aligned = a.track(intermediate)
                    box = tracking_box(aligned, [x,y,w,h])
                    if aligned.get('status') == '模糊':
                        continue
                    point = match_head(template_rgb, template_box, template_seat, intermediate, box)
                    template_seat = point['seat']
                    if template_seat is None:
                        break
                    template_rgb, template_box = intermediate, box
                candidate=match_head(template_rgb, template_box, template_seat,
                                     current, tracking_box(result, [x,y,w,h]))
            previous=None
            if abs(j-i)>1:
                k=j-1 if j>i else j+1
                if times[files[k]] and not outside_window(anchor_time,times[files[k]]):
                    prev_rgb=read(files[k])
                    prev_match=a.track(prev_rgb)
                    if ('cropBox' in prev_match and prev_match.get('status') != '模糊'
                            and not prev_match.get('referenceOnly')):
                        l,t,r,b=prev_match['cropBox']
                        if (r-l)*(b-t)<prev_rgb.shape[0]*prev_rgb.shape[1]:
                            previous=prev_rgb[t:b,l:r]
            _host,agent,model,agent_name,_agents,_models=choice(data.get('host'), need_model=True)
            result=review(rgb,[x,y,w,h],seat,current,result,previous,agent,model,agent_name,
                          candidate=candidate,trace='headTemplate' in data)
            result=finish_visual(result,data,agent_name,model,'single',[j],candidate)

        if result['status']=='成功' and not data.get('previewOnly'):
            key=uuid4().hex
            store.add_export(key,j,result['cropBox'],result['partial'])
            result['download']='/export/'+key
        return jsonify(result)
    except AgentUnavailable as e:
        return jsonify(error=str(e)+'；可点击继续未完成的跟踪重试'),503
    except (ValueError,KeyError,TypeError) as e:
        return jsonify(error=str(e)),400

def attach_export(frame, result):
    result=dict(result)
    result['frame']=int(frame)
    if result.get('status')=='成功' and result.get('cropBox'):
        key=uuid4().hex
        box=[int(v) for v in result['cropBox']]
        store.add_export(key, int(frame), box, bool(result.get('partial')))
        result['download']='/export/'+key
        result['cropBox']=box
    return result


def template_only(data, anchor_index, anchor_rgb, rect, seat):
    batched = 'nexts' in data
    origin = int(data.get('origin', anchor_index))
    if not 0 <= origin < len(files):
        raise ValueError('无效照片')
    origin_time = times[files[origin]]
    if origin_time is None:
        raise ValueError(f'缺少 EXIF 拍摄时间，无法核对 {WINDOW_SECONDS} 秒范围')
    if batched:
        requested = data['nexts']
        if not isinstance(requested, list) or not 1 <= len(requested) <= 6:
            raise ValueError('连拍张数无效')
        requested = [int(frame) for frame in requested]
    else:
        requested = [int(data['next'])]
    direction = 1 if requested[0] > anchor_index else -1
    if (not all(0 <= frame < len(files) for frame in requested)
            or requested != sorted(set(requested), reverse=direction < 0)
            or any((frame - anchor_index) * direction <= 0 for frame in requested)):
        raise ValueError('纯模板匹配需要按时间顺序选择锚点同一侧的照片')

    anchor = Anchor(anchor_rgb, rect, seat=seat, points=data.get('points'))
    x, y, w, h = rect
    previous_rgb = anchor_rgb
    previous_box = (x, y, x+w, y+h)
    previous_seat = (x+seat[0], y+seat[1])
    previous_frame = anchor_index
    results = []
    halt = False
    for frame in range(anchor_index+direction, requested[-1]+direction, direction):
        stamp = times[files[frame]]
        if stamp is None:
            raise ValueError(f'缺少 EXIF 拍摄时间，无法核对 {WINDOW_SECONDS} 秒范围')
        candidate = None
        if outside_window(origin_time, stamp):
            result = dict(status='不再连续', reason=f'与手工锚点相隔超过 {WINDOW_SECONDS} 秒')
        else:
            current = read(files[frame])
            aligned = anchor.track(current)
            result = dict(aligned)
            if aligned['status'] not in ('模糊', '不再连续'):
                # Local alignment compensates for camera motion. Only the duck-head
                # template decides the point, including when bird-lattice validation fails.
                box = None if aligned.get('referenceOnly') else tracking_box(aligned, rect)
                left, top, right, bottom = box or previous_box
                height, width = current.shape[:2]
                box = tuple(map(int, (max(0, left), max(0, top), min(width, right), min(height, bottom))))
                candidate = match_head(previous_rgb, previous_box, previous_seat, current, box,
                                       reject_ambiguous=True)
                point = candidate['seat']
                result['cropBox'] = list(map(int, box))
                result['partial'] = bool(aligned.get('partial'))
                if point is not None:
                    left, top, right, bottom = box
                    result.update(status='成功', seat=point, present=True,
                                  localSeat=[point[0]-left, point[1]-top],
                                  matrix=[[1, 0, left], [0, 1, top]], size=[right-left, bottom-top],
                                  quad=[[left, top], [right, top], [right, bottom], [left, bottom]],
                                  reason=f"纯模板匹配，分数 {candidate['score']:.3f}")
                    for key in ('referenceOnly', 'expectedPoints', 'observedPoints'):
                        result.pop(key, None)
                    previous_rgb, previous_box, previous_seat = current, box, point
                    previous_frame = frame
                else:
                    result.update(status='待人工确认', reason='纯模板匹配：'+'、'.join(candidate['issues']))
        if result['status'] != '成功':
            result.update(seat=None, present=None)
        result['trackingMode'] = 'template'
        if candidate is not None:
            result['headCandidate'] = public_candidate(candidate)
        halt = result['status'] not in ('成功', '模糊')
        if halt or frame in requested:
            results.append(dict(result, frame=frame))
        if halt:
            break

    if not batched:
        return jsonify(attach_export(results[-1]['frame'], results[-1]))
    reanchor = None
    if not halt and previous_frame != anchor_index:
        left, top, right, bottom = previous_box
        reanchor = dict(frame=previous_frame, rect=[left, top, right-left, bottom-top],
                        seat=[previous_seat[0]-left, previous_seat[1]-top])
    return jsonify(results=[attach_export(r['frame'], r) for r in results],
                   halt=halt, reanchor=reanchor)


def visual_batch(data, anchor_index, anchor_rgb, rect, seat):
    if seat is None:
        raise ValueError('标出目标鸭后才能批量跟踪')
    nexts=data.get('nexts')
    if not isinstance(nexts, list) or not 1<=len(nexts)<=6:
        raise ValueError('连拍张数无效')
    origin=int(data.get('origin', anchor_index))
    if not 0<=origin<len(files):
        raise ValueError('无效照片')
    origin_time=times[files[origin]]
    if origin_time is None:
        raise ValueError(f'缺少 EXIF 拍摄时间，无法核对 {WINDOW_SECONDS} 秒范围')
    anchor=Anchor(anchor_rgb, rect, seat=seat, points=data.get('points'))
    record='headTemplate' in data
    use_template=data.get('headTemplate') is True
    x, y, w, h = rect
    template_rgb, template_box = anchor_rgb, (x, y, x+w, y+h)
    template_seat = (x+seat[0], y+seat[1])
    steps=[]
    asks=[]
    seen=set()
    for raw in nexts:
        j=int(raw)
        if j in seen or not 0<=j<len(files) or j==anchor_index:
            raise ValueError('连拍张数无效')
        seen.add(j)
        candidate_time=times[files[j]]
        if candidate_time is None:
            raise ValueError(f'缺少 EXIF 拍摄时间，无法核对 {WINDOW_SECONDS} 秒范围')
        if outside_window(origin_time, candidate_time):
            stopped=dict(status='不再连续', reason=f'与手工锚点相隔超过 {WINDOW_SECONDS} 秒')
            if record:
                stopped=finish_visual(stopped, data, '', '', 'batch', [j], None)
            steps.append(dict(frame=j, ask=False, terminal=True, result=stopped))
            break
        current=read(files[j])
        result=anchor.track(current)
        if result.get('status')=='模糊':
            result.update(seat=None, present=None)
            if record:
                result=finish_visual(result, data, '', '', 'batch', [j], None)
            steps.append(dict(frame=j, ask=False, terminal=False, result=result))
            continue
        crop=None
        if result.get('status')=='成功' and result.get('cropBox') and result.get('matrix'):
            left, top, right, bottom=[int(v) for v in result['cropBox']]
            height, width=current.shape[:2]
            if 0<=left<right<=width and 0<=top<bottom<=height and (right-left)*(bottom-top)<width*height:
                crop=Image.fromarray(current[top:bottom, left:right])
        if crop is None:
            if record:
                result=finish_visual(result, data, '', '', 'batch', [j], None)
            steps.append(dict(frame=j, ask=False, terminal=True, result=result))
            break
        found=None
        if use_template:
            box = (left, top, right, bottom)
            raw_candidate = match_head(template_rgb, template_box, template_seat, current, box)
            found = place_candidate(raw_candidate, (left, top, right-left, bottom-top))
            template_seat = raw_candidate['seat']
            if template_seat is not None:
                template_rgb, template_box = current, box
        step=dict(frame=j, ask=True, current=current, result=result, crop=crop, candidate=found)
        steps.append(step)
        asks.append(step)
    results=[]
    halt=False
    reanchor=None
    cursor=0
    if asks:
        _host, agent, model, agent_name, _agents, _models=choice(data.get('host'), need_model=True)
        notes=[step['candidate'] for step in asks] if use_template else None
        answers=ask_batch([anchor_mark(anchor_rgb, rect, seat), *[step['crop'] for step in asks]],
                          agent, model, notes)
    else:
        agent_name=''
        model=''
        answers=[]
    asked=[step['frame'] for step in asks]
    for step in steps:
        if not step['ask']:
            results.append(attach_export(step['frame'], step['result']))
            if step['terminal']:
                halt=True
                break
            continue
        answer=answers[cursor]
        action, judged=judge(step['result'], answer, seat, agent_name)
        cursor+=1
        if action=='miss':
            action, judged, moved=seek_outside(
                anchor_rgb, rect, seat, step['current'], step['result'], agent, model, agent_name, judged['reason'],
                trace=record)
            relocate=judged.pop('_model', None) if record else None
            if record:
                judged=finish_visual(dict(judged, _model=answer), data, agent_name, model, 'batch', asked, step.get('candidate'))
                if relocate:
                    judged['vision']['relocate']=dict(called=True, modelWhere=relocate.get('where'),
                                                      modelX=relocate.get('x'), modelY=relocate.get('y'))
            if action=='move':
                moved_frame=attach_export(step['frame'], judged)
                results.append(moved_frame)
                reanchor=dict(moved, frame=int(step['frame']))
                break
        elif record:
            judged=finish_visual(dict(judged, _model=answer), data, agent_name, model, 'batch', asked, step.get('candidate'))
        results.append(attach_export(step['frame'], judged))
        if action=='stop':
            halt=True
            break
    return jsonify(results=results, halt=halt, reanchor=reanchor)


@app.post('/export-set')
def export_set():
    data=request.get_json()
    try:
        plan=export_plan.make_plan(data.get('items',[]),files,store,{})
        return jsonify(export_plan.publish(plan,export_plan.output_path(plan['root']),read))
    except (KeyError,ValueError,TypeError,OSError) as exc:
        return jsonify(error=str(exc)),400


@app.post('/export-chat')
def export_chat():
    if (request.host.split(':')[0] not in ('localhost','127.0.0.1')
            or request.headers.get('Origin')!=request.host_url.rstrip('/')):
        return '',403
    data=request.get_json()
    try:
        job=live_status.take_export(data['ticket'],store.batch)
        items=data.get('items',[])
        choices={'all':items,'current':[i for i in items if i['target']==job['target']]}
        return jsonify(export_plan.chat_export(job,choices,files,store,read))
    except (KeyError,ValueError,TypeError,OSError) as exc:
        return jsonify(error=str(exc)),400


@lru_cache(maxsize=64)
def crop_jpeg(path, box, batch):
    left, top, right, bottom = box
    rgb = read(path)
    height, width = rgb.shape[:2]
    if not (0 <= left < right <= width and 0 <= top < bottom <= height): return None
    if (right - left) * (bottom - top) >= width * height: return None
    buf = io.BytesIO()
    Image.fromarray(rgb[top:bottom, left:right]).save(buf, format='JPEG', quality=90)
    return buf.getvalue()

@app.get('/crop-preview/<int:i>')
def crop_preview(i):
    if i >= len(files): return '', 404
    try:
        box = tuple(int(request.args[k]) for k in ('l', 't', 'r', 'b'))
    except (KeyError, ValueError):
        return '', 400
    data = crop_jpeg(files[i], box, store.batch)
    if data is None: return '', 400
    return send_file(io.BytesIO(data), mimetype='image/jpeg')

@app.get('/export/<key>')
def export(key):
    item=store.export(key)
    if item is None: return '',404
    frame,(left,top,right,bottom),partial=item
    path=files[frame]
    pixels=read(path)[top:bottom,left:right]
    buf=io.BytesIO()
    Image.fromarray(pixels).save(buf,format='JPEG',quality=95)
    buf.seek(0)
    return send_file(buf,mimetype='image/jpeg',as_attachment=True,
                     download_name=path.stem+'.jpg')

from identification import configure
with app.app_context():
    g.workspace = initial
    configure(app,store,files,times,read)

if __name__=='__main__':
    app.run(host='127.0.0.1',port=8764)
