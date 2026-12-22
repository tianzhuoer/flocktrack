"""Compare metadata-free local crops with the selected agent CLI."""
import base64
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from threading import Lock

import numpy as np
from PIL import Image, ImageDraw
from tracking import geometry, apply
from head_template import candidate_note, place_candidate


class AgentUnavailable(RuntimeError):
    pass


FIELDS = {
    'region': {'type':'string','enum':['aligned','uncertain','blurred']},
    'target': {'type':'string','enum':['visible','absent','uncertain']},
    'x': {'type':'number'}, 'y': {'type':'number'}, 'reason': {'type':'string'}
}
SCHEMA = dict(type='object', properties=FIELDS, required=list(FIELDS), additionalProperties=False)
NAMES = {'codex':'Codex','claude':'Claude','cursor':'Cursor','dsh':'DeepSeek Harness (dsh)'}
STATE = Path(os.environ.get('FLOCK_STATE_DIR', Path.home()/'Library/Application Support/Flock Crop'))
_lock = Lock()
_cache = {}


def resolve_host(requested):
    for value in (requested, os.environ.get('FLOCK_HOST', '')):
        value = (value or '').strip().lower()
        if value == 'orca' or value in NAMES:
            return value
    return 'orca'


def binary_for(agent):
    commands = {'codex':('codex',),'claude':('claude',),'cursor':('cursor-agent','agent'),'dsh':('dsh',)}
    if agent not in commands:
        return None
    for name in commands[agent]:
        found = shutil.which(name)
        if found:
            return found
    fallback = {'codex':Path.home()/'.local/bin/codex','claude':Path('/opt/homebrew/bin/claude'),
                'cursor':Path.home()/'.local/bin/cursor-agent','dsh':Path('/opt/homebrew/bin/dsh')}[agent]
    return str(fallback) if fallback.exists() else None


def command_env(binary):
    env = os.environ.copy()
    env['PATH'] = os.pathsep.join([str(Path(binary).parent), '/opt/homebrew/bin', env.get('PATH', '')])
    return env


def orca_binary():
    configured = os.environ.get('ORCA_CLI_COMMAND') or shutil.which('orca')
    if configured:
        return configured
    bundled = Path('/Applications/Orca.app/Contents/Resources/bin/orca')
    return str(bundled) if bundled.exists() else 'orca'


def orca_json(args):
    binary = orca_binary()
    run = subprocess.run([binary, *args, '--json'], capture_output=True, text=True, timeout=40)
    start = run.stdout.find('{')
    if run.returncode or start < 0:
        raise OSError(run.stderr.strip() or 'orca 没有返回结果')
    return json.loads(run.stdout[start:])


def installed():
    now = time.time()
    hit = _cache.get('agents')
    if hit and now - hit[0] < 60:
        return hit[1]
    try:
        found = orca_json(['agent', 'installed'])['result']['agents']
    except (OSError, json.JSONDecodeError, KeyError, subprocess.TimeoutExpired):
        found = [{'id':agent, 'name':NAMES[agent]} for agent in NAMES]
    agents = [{'id':item['id'], 'name':item.get('name') or NAMES[item['id']]}
              for item in found if item.get('id') in NAMES and binary_for(item['id'])]
    if binary_for('dsh') and not any(item['id'] == 'dsh' for item in agents):
        agents.append({'id':'dsh', 'name':NAMES['dsh']})
    _cache['agents'] = (now, agents)
    return agents


def model_list(agent):
    if agent == 'dsh':
        return [{'id':'headless-default', 'label':'使用 dsh headless 配置的模型', 'default':True}]
    now = time.time()
    hit = _cache.get(('models', agent))
    if hit and now - hit[0] < 600:
        return hit[1]
    try:
        raw = orca_json(['agent', 'models', '--agent', agent])['result']['models']
    except (OSError, json.JSONDecodeError, KeyError, subprocess.TimeoutExpired):
        raw = []
    models = [{'id':item['id'], 'label':item.get('label') or item['id'], 'default':bool(item.get('isDefault'))}
              for item in raw if item.get('id')]
    if models:
        _cache[('models', agent)] = (now, models)
    return models


def settings():
    path = STATE / 'vision.json'
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    if not isinstance(data.get('models'), dict):
        data['models'] = {}
    return data


def write_settings(data):
    STATE.mkdir(parents=True, exist_ok=True)
    path = STATE / 'vision.json'
    temporary = path.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False))
    temporary.replace(path)


def pick_model(agent, saved, models):
    ids = [item['id'] for item in models]
    if saved in ids:
        return saved
    for item in models:
        if item['default']:
            return item['id']
    if agent == 'codex' and 'gpt-6.1-sol' in ids:
        return 'gpt-6.1-sol'
    return ids[0] if ids else (saved or '')


def choice(host, need_model=False):
    host = resolve_host(host)
    with _lock:
        data = settings()
    agents = installed()
    ids = [item['id'] for item in agents]
    agent = host if host in NAMES else (data.get('agent') if data.get('agent') in ids else None)
    if agent not in ids:
        agent = 'codex' if 'codex' in ids else (ids[0] if ids else None)
    if agent is None:
        raise AgentUnavailable('没有可用的视觉跟踪 CLI')
    models = model_list(agent)
    model = pick_model(agent, data['models'].get(agent), models)
    if need_model and not model:
        raise AgentUnavailable(f'{NAMES[agent]} 没有可选模型')
    return host, agent, model, NAMES[agent], agents, models


def describe(host):
    host, agent, model, _name, agents, models = choice(host)
    return {'host':host, 'chooseAgent':host == 'orca', 'agent':agent, 'model':model,
            'agents':[{'id':item['id'], 'name':item['name']} for item in agents],
            'models':[{'id':item['id'], 'label':item['label']} for item in models],
            'error':None if models else f'暂时没有读到 {NAMES[agent]} 的模型列表'}


def save_choice(host, agent, model):
    host = resolve_host(host)
    agents = installed()
    ids = [item['id'] for item in agents]
    if host in NAMES:
        agent = host
    if agent not in ids:
        raise AgentUnavailable('这个 agent 不可用')
    models = model_list(agent)
    with _lock:
        data = settings()
        if model in {item['id'] for item in models}:
            data['models'][agent] = model
        elif agent not in data['models']:
            data['models'][agent] = pick_model(agent, None, models)
        if host == 'orca':
            data['agent'] = agent
        write_settings(data)
    return describe(host)


def payload(data):
    if isinstance(data, dict) and isinstance(data.get('structured_output'), dict):
        data = data['structured_output']
    if isinstance(data, dict) and isinstance(data.get('result'), str) and not any(
            key in data for key in ('region', 'frames', 'where')):
        text = data['result'].strip()
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            start, end = text.find('{'), text.rfind('}')
            if start < 0 or end <= start:
                raise ValueError()
            data = json.loads(text[start:end + 1])
    return data


def checked(data, name):
    data = payload(data)
    if data['region'] not in FIELDS['region']['enum'] or data['target'] not in FIELDS['target']['enum']:
        raise ValueError()
    if not isinstance(data['reason'], str) or not all(math.isfinite(data[key]) for key in ('x', 'y')):
        raise ValueError()
    return data


def frames_schema(count):
    item = dict(type='object', properties=FIELDS, required=list(FIELDS), additionalProperties=False)
    return dict(type='object', additionalProperties=False, required=['frames'], properties={
        'frames': dict(type='array', minItems=count, maxItems=count, items=item)})


def checked_frames(data, count):
    data = payload(data)
    frames = data.get('frames') if isinstance(data, dict) else None
    if not isinstance(frames, list) or len(frames) != count:
        raise ValueError()
    return [checked(frame, '') for frame in frames]


WHERE = {
    'where': {'type': 'string', 'enum': ['inside', 'outside', 'gone', 'uncertain']},
    'x': {'type': 'number'}, 'y': {'type': 'number'}, 'reason': {'type': 'string'},
}
WHERE_SCHEMA = dict(type='object', properties=WHERE, required=list(WHERE), additionalProperties=False)


def checked_where(data, name):
    data = payload(data)
    if data.get('where') not in WHERE['where']['enum']:
        raise ValueError()
    if not isinstance(data.get('reason'), str) or not all(math.isfinite(data[key]) for key in ('x', 'y')):
        raise ValueError()
    return data


def fail(name, run):
    detail = f'{run.stderr}\n{run.stdout}'.lower()
    if 'usage limit' in detail or 'quota' in detail or 'rate limit' in detail:
        raise AgentUnavailable(f'{name} 额度暂不可用')
    raise AgentUnavailable(f'{name} 请求失败，请检查本机登录和网络')


def infer(images, prompt, agent, model, schema=None, validate=None, timeout=None):
    if agent not in NAMES:
        raise AgentUnavailable(f'{agent} 不能用于视觉跟踪')
    name = NAMES[agent]
    binary = binary_for(agent)
    if not binary:
        raise AgentUnavailable(f'{name} 未安装')
    schema = SCHEMA if schema is None else schema
    if validate is None:
        validate = checked
    if timeout is None:
        timeout = 360 if agent == 'cursor' else 150
    with tempfile.TemporaryDirectory(prefix='flock-vision-') as tmp:
        root = Path(tmp)
        names = []
        for i, image in enumerate(images):
            filename = f'crop{i}.jpg'
            image.save(root / filename, quality=96)
            names.append(filename)
        if agent == 'codex':
            (root / 'schema.json').write_text(json.dumps(schema))
            args = [binary, 'exec', '--ignore-user-config', '--ephemeral', '--skip-git-repo-check',
                    '--model', model, '-c', 'model_reasoning_effort="medium"',
                    '--sandbox', 'read-only', '-c', 'features.shell_tool=false',
                    '--output-schema', 'schema.json', '-o', 'answer.json']
            args.extend(part for filename in names for part in ('-i', filename))
            args.append('-')
            text = prompt
        elif agent == 'cursor':
            # Images go in the first message. Asking this CLI to open the files
            # turns it into a coding session that keeps calling tools and never
            # returns the tracking JSON.
            text = (prompt + '\n这些照片已按顺序附在这条消息里。只返回符合以下结构的 JSON 对象。'
                    + json.dumps(schema, ensure_ascii=False))
            excluded = ','.join([
                'shellToolCall', 'writeShellStdinToolCall', 'globToolCall', 'grepToolCall',
                'readToolCall', 'lsToolCall', 'editToolCall', 'deleteToolCall', 'taskToolCall',
                'webSearchToolCall', 'webFetchToolCall', 'semSearchToolCall', 'mcpToolCall',
                'generateImageToolCall', 'computerUseToolCall', 'awaitToolCall'])
            args = [binary, '-p', '--model', model, '--output-format', 'json', '--mode', 'ask',
                    '--trust', '--sandbox', 'disabled', '--disable-indexing',
                    '--exclude-tools', excluded, '--workspace', str(root)]
            args.extend(part for filename in names for part in ('--image', filename))
            args.append(text)
            delivered = None
        elif agent == 'dsh':
            args = [binary, 'headless', '--permission-mode', 'read-only', '--approval-policy', 'never', '-']
            task = prompt.replace('不调用任何工具。', '')
            delivered = ('请先用 read_image 按顺序查看当前目录中的每一张图片：' + '、'.join(names)
                         + '。随后仅根据这些图片作答。' + task
                         + '\n仅返回符合以下结构的 JSON：' + json.dumps(schema, ensure_ascii=False))
        elif agent == 'claude':
            # The pictures travel inside the message. A Read-tool instruction
            # makes Claude open the files as a coding task.
            content = [{'type':'text','text':prompt}]
            for filename in names:
                content.append({'type':'image','source':{'type':'base64','media_type':'image/jpeg',
                    'data':base64.b64encode((root/filename).read_bytes()).decode()}})
            delivered = json.dumps({'type':'user','message':{'role':'user','content':content}}, ensure_ascii=False)+'\n'
            args = [binary, '-p', '--input-format', 'stream-json', '--output-format', 'stream-json', '--verbose',
                    '--model', model, '--json-schema', json.dumps(schema), '--tools', '',
                    '--permission-mode', 'dontAsk', '--no-session-persistence']
        else:
            raise AgentUnavailable(f'{name} 不能用于视觉跟踪')
        try:
            run = subprocess.run(args, stdin=subprocess.DEVNULL if agent == 'cursor' else None,
                                 input=prompt if agent == 'codex' else delivered, text=True, cwd=root,
                                 capture_output=True, timeout=timeout, env=command_env(binary))
            if run.returncode:
                fail(name, run)
            if agent == 'codex':
                raw = json.loads((root / 'answer.json').read_text())
            elif agent == 'claude':
                raw = None
                for line in run.stdout.splitlines():
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if item.get('type') == 'result':
                        raw = item
                if not raw or raw.get('is_error'):
                    raise ValueError()
            else:
                text = run.stdout.strip()
                try:
                    raw = json.loads(text)
                except json.JSONDecodeError:
                    start, end = text.find('{'), text.rfind('}')
                    if start < 0 or end <= start:
                        raise
                    raw = json.loads(text[start:end + 1])
            return validate(raw, name)
        except subprocess.TimeoutExpired as exc:
            raise AgentUnavailable(f'{name} 视觉请求超过 {timeout} 秒，请重试') from exc
        except AgentUnavailable:
            raise
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            raise AgentUnavailable(f'{name} 未返回有效的视觉结果，请重试') from exc


IDENTIFY_TARGET = (
    '用两类线索确认同一个体。'
    '外观和相对位置：比较整只鸟的体型、羽色、身体轮廓和姿态，以及它相对邻鸟和可辨背景的位置。'
    '头和嘴是辅助线索；看不见头部时，仍可用其余可见特征确认。'
    '移动方向：沿给出的帧序查看目标相对周围参照的位置变化，考虑镜头和裁图带来的整体位移。'
    '根据跨帧位移判断移动方向，头部朝向单独判断。缺少可靠参照时，只用能从画面确认的线索。'
    '结合两类线索区分相似邻鸟；目标移动不代表取景未对上。')
TARGET_POINT = (
    '确认目标后，能看到锚点橙圈所标的部位就标同一部位；该部位看不见时，'
    '可标目标可见身体的中心。reason 用简短中文说明用到的线索和所标部位。')
SINGLE_PROMPT = (
    '仅根据随附照片做跨帧个体跟踪，不调用任何工具。'
    '第一张是带橙圈的锚点，第二张是干净锚点。倒数第二张是当前帧的完整关注区及其边缘；'
    '如果第二张和当前帧之间还有一张，那是过渡帧。最后一张是辅助放大对比条。'
    + IDENTIFY_TARGET + TARGET_POINT +
    '能认出同一只鸟就返回 visible；有证据表明鸟已离开关注区时返回 absent；无法确认时返回 uncertain。'
    'region 根据当前帧完整关注区判断。visible 时，x,y 一律用倒数第二张整图的归一化坐标，'
    '左上是 0,0，右下是 1,1。其余情况坐标填 0。')


def single_prompt(note=None):
    return SINGLE_PROMPT if not note else SINGLE_PROMPT + note


def verify_moved_point(marked_anchor, current_image, xy, agent, model):
    marked_current = current_image.copy()
    width, height = marked_current.size
    px, py = xy[0]*width, xy[1]*height
    radius = max(7, min(width, height)//20)
    ImageDraw.Draw(marked_current).ellipse((px-radius, py-radius, px+radius, py+radius),
                                            outline='#80e9ff', width=2)
    prompt = (
        '仅根据照片复核同一只鸟，不调用任何工具。图一橙圈指定锚点目标，图二青圈标出当前帧待复核的位置。'
        + IDENTIFY_TARGET + TARGET_POINT +
        '请检查青圈是否落在同一只鸟身上。仅当确认是同一只，而且青圈指向它时返回 visible。'
        '相似邻鸟、浪花或证据不足时返回 uncertain。如果有离开证据，返回 absent。'
        'region 根据图二取景独立判断。visible 时按图二整图给出归一化坐标，其余情况坐标给 0。')
    return infer([marked_anchor, marked_current], prompt, agent, model)


def review(anchor_rgb, rect, seat, current, result, previous=None, agent='codex', model='gpt-6.1-sol',
           agent_name='Codex', candidate=None, trace=False):
    x,y,w,h=rect
    matrix=np.float64(result.get('matrix',[[1,0,x],[0,1,y]]))
    bounds=apply(matrix,[[0,0],[w,h]])
    left,top=np.maximum(0,np.floor(bounds[0])).astype(int)
    right,bottom=np.minimum(current.shape[1::-1],np.ceil(bounds[1])).astype(int)
    if left>=right or top>=bottom: return result
    # Only bounded subject crops leave the machine, never an entire frame.
    if w*h>=anchor_rgb.shape[0]*anchor_rgb.shape[1] or (right-left)*(bottom-top)>=current.shape[0]*current.shape[1]:
        raise AgentUnavailable('请选择局部关注区')
    first=Image.fromarray(anchor_rgb[y:y+h,x:x+w])
    marked=first.copy()
    dx,dy=seat
    draw=ImageDraw.Draw(marked)
    radius=max(8,min(w,h)//20)
    draw.ellipse((dx-radius,dy-radius,dx+radius,dy+radius),outline='#ffad35',width=2)
    images=[marked,first]
    if previous is not None and previous.size:
        images.append(Image.fromarray(previous))
    height,width=current.shape[:2]
    pad=max(8,min(64,round(min(right-left,bottom-top)*.12)))
    l,t=max(0,left-pad),max(0,top-pad)
    rgt,btm=min(width,right+pad),min(height,bottom+pad)
    if (rgt-l)*(btm-t)>=width*height:
        l,t,rgt,btm=left,top,right,bottom
    images.append(Image.fromarray(current[t:btm,l:rgt]))
    # Give the model native detail at two scales. Each lower row image has
    # the same field of view around the predicted (not detected) seat.
    closeups=[]
    half=max(30,min(72,round(min(w,h)*.2)))
    def closeup(image,cx,cy,scale):
        side=min(image.width,image.height,max(2,round(2*half*scale)))
        x0=max(0,min(image.width-side,round(cx-side/2)))
        y0=max(0,min(image.height-side,round(cy-side/2)))
        closeups.append(image.crop((x0,y0,x0+side,y0+side)).resize((280,280),Image.Resampling.LANCZOS))
        return x0,y0,side
    closeup(first,dx,dy,1)
    if len(images)==4:
        mid=images[2]
        closeup(mid,dx/w*mid.width,dy/h*mid.height,mid.width/w)
    expected=apply(matrix,[seat])[0]
    closeup(images[-1],expected[0]-l,expected[1]-t,matrix[0,0])
    strip=Image.new('RGB',(len(closeups)*280,280))
    for k,im in enumerate(closeups):strip.paste(im,(280*k,0))
    images.append(strip)
    placed=None if candidate is None else place_candidate(candidate,(l,t,rgt-l,btm-t))
    prompt=single_prompt(candidate_note(placed,'倒数第二张当前帧'))
    out=infer(images,prompt,agent,model)
    def emit(payload):
        if not trace:
            return payload
        payload=dict(payload)
        payload['_model']=dict(region=out['region'],target=out['target'],x=out['x'],y=out['y'])
        if placed is not None:
            payload['_candidate']=placed
        return payload
    r=geometry(matrix,w,h,seat)
    r.update(cropBox=[int(v) for v in (left,top,right,bottom)],partial=bool(
        np.any(bounds[0]<0) or np.any(bounds[1]>current.shape[1::-1])),
        present=None,seat=None,reason=agent_name+' 视觉跟踪：'+out['reason'])
    if out['region']=='blurred':return emit(dict(r,status='模糊'))
    if out['region']!='aligned' or out['target']=='uncertain':return emit(dict(r,status='待人工确认'))
    if out['target']=='absent':return emit(dict(r,status='成功',present=False))
    if not all(0<=out[k]<1 for k in ('x','y')): return emit(dict(r,status='待人工确认'))
    point=[float(l+out['x']*(rgt-l)),float(t+out['y']*(btm-t))]
    if not (left<=point[0]<right and top<=point[1]<bottom):
        return emit(dict(r,status='待人工确认',seat=point,reason=r['reason']+'；候选目标在关注区边缘外，请核对'))
    # A large displacement can be real motion or a switch to a nearby bird.
    limit = max(16, min(36, min(w, h)*.08))
    if np.linalg.norm(np.array(point)-expected)/abs(matrix[0,0]) > limit:
        checked = verify_moved_point(marked, images[-2], (out['x'], out['y']), agent, model)
        confirmed = [l+checked['x']*(rgt-l), t+checked['y']*(btm-t)]
        agrees = np.linalg.norm(np.subtract(confirmed, point)) <= limit*abs(matrix[0,0])
        if checked['region'] != 'aligned' or checked['target'] != 'visible' or not agrees:
            return emit(dict(r,status='待人工确认',seat=point,
                        reason=r['reason']+'；移动较远，整鸟复核未确认：'+checked['reason']))
        r['reason'] += '；移动较远，整鸟复核确认：'+checked['reason']
    return emit(dict(r,status='成功',present=True,seat=point,
                localSeat=((np.array(point)-matrix[:,2])/matrix[0,0]).tolist()))


AREA_LIMIT = 1024 * 768 * 13 // 10
RELOCATE_PROMPT = (
    '仅根据随附照片判断同一只鸟，不调用任何工具。'
    '图一橙圈是要跟踪的鸟。图二是围绕原关注区加宽的一块画面，橙色矩形是原来的关注区。'
    + IDENTIFY_TARGET + TARGET_POINT +
    'where 只取一个：inside 表示仍在橙色矩形里；outside 表示还在图二里但已经出了橙色矩形；'
    'gone 表示有证据表明已经离开场景；uncertain 表示无法确认。'
    'inside 或 outside 时，x,y 用图二整幅的归一化坐标，左上是 0,0，右下是 1,1。'
    'gone 或 uncertain 时坐标给 0。')


def batch_prompt(count, candidates=None):
    text = (
        '仅根据随附照片做跨帧个体跟踪，不调用任何工具。'
        '图一橙圈是要跟踪的那只鸟。后面按顺序是同一段连拍里已经放到位的关注区，共 '
        f'{count} 张，与返回的 frames 一一对应。'
        + IDENTIFY_TARGET + TARGET_POINT +
        '能认出同一只返回 visible，并给出该张完整关注区内的归一化坐标，左上是 0,0，右下是 1,1。'
        '无法确认返回 uncertain；有证据表明已离开关注区时返回 absent。'
        'region 单独判断这张关注区的取景：aligned、uncertain 或 blurred。'
        'frames 的长度必须等于关注区张数，顺序一致。reason 用简短中文。'
        '坐标在 absent、uncertain 或取景未对上时给 0。')
    if not candidates:
        return text
    return text + ''.join(candidate_note(item, f'第{i}张') for i, item in enumerate(candidates, 1))


def anchor_mark(anchor_rgb, rect, seat):
    x, y, w, h = (int(v) for v in rect)
    marked = Image.fromarray(anchor_rgb[y:y + h, x:x + w])
    radius = max(8, min(w, h) // 20)
    dx, dy = float(seat[0]), float(seat[1])
    ImageDraw.Draw(marked).ellipse(
        (dx - radius, dy - radius, dx + radius, dy + radius), outline='#ffad35', width=2)
    return marked


def wide_bounds(left, top, right, bottom, width, height):
    """Expand the placed box by up to its own size, without becoming the whole frame."""
    bw, bh = max(1, right - left), max(1, bottom - top)
    for grow in (1, .75, .5, .25):
        l = max(0, int(math.floor(left - bw * grow)))
        t = max(0, int(math.floor(top - bh * grow)))
        r = min(width, int(math.ceil(right + bw * grow)))
        b = min(height, int(math.ceil(bottom + bh * grow)))
        if ((r - l) < width or (b - t) < height) and ((r - l) > bw or (b - t) > bh):
            return l, t, r, b
    return int(left), int(top), int(right), int(bottom)


def shifted_rect(px, py, seat, w, h, width, height):
    """Slide a box of the same size so the bird keeps its seat, then clamp it onto the photo."""
    sx, sy = float(seat[0]), float(seat[1])
    w, h = int(w), int(h)
    nx, ny = int(round(px - sx)), int(round(py - sy))
    clamped = nx < 0 or ny < 0 or nx + w > width or ny + h > height
    nx = min(max(0, nx), max(0, width - w))
    ny = min(max(0, ny), max(0, height - h))
    local = [min(max(px - nx, 0), w - 1e-3), min(max(py - ny, 0), h - 1e-3)]
    return nx, ny, local, clamped


def placed_box(lattice, seat):
    matrix = np.float64(lattice['matrix'])
    w, h = float(lattice['size'][0]), float(lattice['size'][1])
    scale = abs(float(matrix[0, 0])) or 1.0
    pw, ph = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    local = [float(seat[0]) * scale, float(seat[1]) * scale]
    if pw * ph > AREA_LIMIT:
        k = math.sqrt(AREA_LIMIT / (pw * ph))
        local = [v * k for v in local]
        pw, ph = max(1, int(pw * k)), max(1, int(ph * k))
    return pw, ph, [min(max(local[0], 0), pw - 1e-3), min(max(local[1], 0), ph - 1e-3)]


def visible_at(lattice, point, seat, reason):
    left, top, right, bottom = (int(v) for v in lattice['cropBox'])
    if not (left <= point[0] < right and top <= point[1] < bottom):
        return None
    matrix = np.float64(lattice['matrix'])
    w, h = float(lattice['size'][0]), float(lattice['size'][1])
    expected = apply(matrix, [seat])[0]
    scale = abs(float(matrix[0, 0])) or 1.0
    residual = float(np.linalg.norm(np.asarray(point, float) - expected) / scale)
    limit = max(16, min(36, min(w, h) * .08))
    base = dict(lattice)
    base.update(reason=reason, present=None)
    if residual > limit:
        base.update(status='待人工确认', seat=[float(point[0]), float(point[1])],
                    reason=reason + f'；候选点偏离预计座位 {residual:.0f} 像素，请核对是否为邻鸟')
        return 'stop', base
    local = ((np.asarray(point, float) - matrix[:, 2]) / scale).tolist()
    base.update(status='成功', present=True, seat=[float(point[0]), float(point[1])], localSeat=local)
    return 'ok', base


def judge(lattice, out, seat, agent_name):
    reason = f"{agent_name} 视觉跟踪：{out['reason']}"
    base = dict(lattice)
    base.update(reason=reason, present=None)
    if out['region'] == 'blurred':
        base.update(status='模糊', seat=None)
        return 'ok', base
    if out['region'] != 'aligned':
        base.update(status='待人工确认', seat=None)
        return 'stop', base
    if out['target'] in ('absent', 'uncertain'):
        return 'miss', base
    if not all(0 <= float(out[key]) <= 1 for key in ('x', 'y')):
        base.update(status='待人工确认', seat=None)
        return 'stop', base
    left, top, right, bottom = (int(v) for v in lattice['cropBox'])
    point = [left + float(out['x']) * (right - left), top + float(out['y']) * (bottom - top)]
    decided = visible_at(lattice, point, seat, reason)
    if decided is None:
        return 'miss', base
    return decided


def left_scene(lattice, reason):
    base = dict(lattice)
    base.update(status='成功', present=False, seat=None, reason=reason + '；目标已离开场景，这一侧停止')
    return 'stop', base, None


def seek_outside(anchor_rgb, rect, seat, current, lattice, agent, model, agent_name, prior_reason, trace=False):
    left, top, right, bottom = (int(v) for v in lattice['cropBox'])
    height, width = current.shape[:2]
    bounds = wide_bounds(left, top, right, bottom, width, height)
    if bounds == (left, top, right, bottom):
        base = dict(lattice)
        base.update(status='成功', present=False, seat=None,
                    reason=prior_reason + '；关注区外已经没有可看的画面，这一侧停止')
        return 'stop', base, None
    wl, wt, wr, wb = bounds
    image = Image.fromarray(current[wt:wb, wl:wr])
    ImageDraw.Draw(image).rectangle(
        (left - wl, top - wt, max(left - wl, right - wl - 1), max(top - wt, bottom - wt - 1)),
        outline='#ffad35', width=2)
    timeout = 360 if agent == 'cursor' else 150
    out = infer([anchor_mark(anchor_rgb, rect, seat), image], RELOCATE_PROMPT, agent, model,
                schema=WHERE_SCHEMA, validate=checked_where, timeout=timeout)
    reason = f"{agent_name} 视觉跟踪：{out['reason']}"

    def emit(payload):
        if not trace:
            return payload
        payload = dict(payload)
        payload['_model'] = dict(where=out['where'], x=out['x'], y=out['y'])
        return payload

    where = out['where']
    point = None
    if where in ('inside', 'outside') and all(0 <= float(out[key]) <= 1 for key in ('x', 'y')):
        px = wl + float(out['x']) * (wr - wl)
        py = wt + float(out['y']) * (wb - wt)
        if 0 <= px < width and 0 <= py < height:
            point = [px, py]
    if where == 'uncertain' or (where in ('inside', 'outside') and point is None):
        base = dict(lattice)
        base.update(status='待人工确认', present=None, seat=None, reason=reason)
        return 'stop', emit(base), None
    if where == 'gone' or point is None:
        action, result, moved = left_scene(lattice, reason)
        return action, emit(result), moved
    if left <= point[0] < right and top <= point[1] < bottom:
        decided = visible_at(lattice, point, seat, reason)
        if decided is None:
            action, result, moved = left_scene(lattice, reason)
            return action, emit(result), moved
        action, result = decided
        return action, emit(result), None
    pw, ph, local = placed_box(lattice, seat)
    if pw > width or ph > height:
        k = min(width / pw, height / ph)
        pw, ph = max(1, int(pw * k)), max(1, int(ph * k))
        local = [min(max(local[0] * k, 0), pw - 1e-3), min(max(local[1] * k, 0), ph - 1e-3)]
    nx, ny, new_seat, clamped = shifted_rect(point[0], point[1], local, pw, ph, width, height)
    moved = geometry(np.float64([[1, 0, nx], [0, 1, ny]]), pw, ph, new_seat)
    moved.update(status='成功', present=True, partial=bool(clamped or lattice.get('partial')),
                 cropBox=[int(nx), int(ny), int(nx + pw), int(ny + ph)],
                 reason=reason + '；目标移出原关注区，框已跟着移动')
    return 'move', emit(moved), {'rect': [int(nx), int(ny), int(pw), int(ph)],
                                 'seat': [float(new_seat[0]), float(new_seat[1])]}


def ask_batch(crops, agent, model, candidates=None):
    count = len(crops) - 1
    if candidates is not None and len(candidates) != count:
        raise ValueError('模板候选数量与连拍不一致')
    timeout = 360 if agent == 'cursor' else 240
    return infer(crops, batch_prompt(count, candidates), agent, model, schema=frames_schema(count),
                 validate=lambda data, name: checked_frames(data, count), timeout=timeout)
