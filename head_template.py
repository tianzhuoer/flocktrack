"""Sequential grayscale template matching for local duck-head tracking."""

import cv2 as cv
import numpy as np

from tracking import apply

REFERENCE_SIZE = 220
TEMPLATE_HALF = 15
SEARCH_RADIUS = 24
SCORE_FLOOR = 0.42


def _blank(issues, score=None):
    return dict(available=False, reliable=False, seat=None, score=score, issues=list(issues),
                norm=None, givenToModel=False)


def _gray(rgb):
    # Use the integer grayscale conversion from the original dsh run.
    r, g, b = np.moveaxis(rgb.astype(np.int32), -1, 0)
    return ((299 * r + 587 * g + 114 * b) // 1000).astype(np.uint8)


def tracking_box(result, rect):
    """Return an aligned crop in full-image coordinates."""
    if result.get('cropBox'):
        return tuple(result['cropBox'])
    if result.get('matrix') is None:
        return None
    _, _, w, h = rect
    start, end = apply(np.asarray(result['matrix']), [[0, 0], [w, h]])
    return (*np.floor(start).astype(int), *np.ceil(end).astype(int))


def match_head(previous_rgb, previous_box, seat, current_rgb, current_box, *, reject_ambiguous=False):
    """Match the head around the last local crop position, as in the dsh run."""
    if seat is None:
        return _blank(['上一帧无有效模板点'])
    if current_box is None:
        return _blank(['无几何预测'])
    left, top, right, bottom = previous_box
    x0, y0, x1, y1 = current_box
    sw, sh = right - left, bottom - top
    dw, dh = x1 - x0, y1 - y0
    if min(sw, sh, dw, dh) <= 0:
        return _blank(['模板不足'])
    cx, cy = (float(seat[0]) - left, float(seat[1]) - top)
    half = min(round(min(sw, sh) * TEMPLATE_HALF / REFERENCE_SIZE),
               int(cx), int(cy), int(sw - cx), int(sh - cy))
    if half < 3:
        return _blank(['模板不足'])
    sx, sy = round(seat[0]), round(seat[1])
    if not (half <= sx <= previous_rgb.shape[1] - half
            and half <= sy <= previous_rgb.shape[0] - half):
        return _blank(['模板不足'])
    template = _gray(previous_rgb[sy-half:sy+half, sx-half:sx+half])
    tw, th = max(2, round(2 * half * dw / sw)), max(2, round(2 * half * dh / sh))
    if (tw, th) != template.shape[::-1]:
        template = cv.resize(template, (tw, th), interpolation=cv.INTER_LINEAR)
    if float(template.std()) < 1:
        return _blank(['模板不足'])
    radius = max(1, round(min(dw, dh) * SEARCH_RADIUS / REFERENCE_SIZE))
    dx, dy = round(x0 + cx * dw / sw), round(y0 + cy * dh / sh)
    ox = max(0, x0, dx - tw // 2 - radius)
    oy = max(0, y0, dy - th // 2 - radius)
    ex = min(current_rgb.shape[1], x1, dx - tw // 2 + radius + tw)
    ey = min(current_rgb.shape[0], y1, dy - th // 2 + radius + th)
    if ex - ox < tw or ey - oy < th:
        return _blank(['模板超出画面'])
    search = _gray(current_rgb[oy:ey, ox:ex])
    matches = cv.matchTemplate(search, template, cv.TM_CCOEFF_NORMED)
    _, score, _, (mx, my) = cv.minMaxLoc(matches)
    if score < SCORE_FLOOR:
        return _blank(['匹配分数低'], round(score, 3))
    if reject_ambiguous:
        # Nearby peaks can describe the same head. Check only distinct positions.
        cv.ellipse(matches, (mx, my), (max(1, tw // 2), max(1, th // 2)), 0, 0, 360, -1, -1)
        second = float(matches.max())
        if second >= max(SCORE_FLOOR, score * 0.92):
            return _blank(['多个相近匹配峰'], round(score, 3))
    return dict(available=True, reliable=True, seat=[ox + mx + tw // 2, oy + my + th // 2],
                score=round(score, 3), issues=[], norm=None, givenToModel=False)


def place_candidate(candidate, box):
    """Express a full-image candidate in the normalized box the model is asked to use."""
    out = dict(candidate or _blank(['无几何预测']))
    out['issues'] = list(out.get('issues') or [])
    out['norm'] = None
    out['givenToModel'] = False
    seat = out.get('seat')
    if not out.get('available') or not seat or box is None:
        return out
    x0, y0, bw, bh = box
    if bw <= 0 or bh <= 0:
        return out
    nx = (float(seat[0]) - x0) / bw
    ny = (float(seat[1]) - y0) / bh
    if 0 <= nx <= 1 and 0 <= ny <= 1:
        out['norm'] = [round(nx, 4), round(ny, 4)]
        out['givenToModel'] = True
        return out
    out['givenToModel'] = False
    out['reliable'] = False
    if '不在模型画面内' not in out['issues']:
        out['issues'].append('不在模型画面内')
    return out


def candidate_note(candidate, cell):
    """Sentence appended to the original prompt. None leaves that prompt unchanged."""
    if not candidate or not candidate.get('givenToModel') or not candidate.get('norm'):
        return ''
    nx, ny = candidate['norm']
    quality = '较高' if candidate.get('reliable') else '不足'
    cause = ''
    if not candidate.get('reliable') and candidate.get('issues'):
        cause = '，原因是' + '、'.join(candidate['issues'])
    return (f'本机鸭头模板在{cell}提供搜索起点，归一化坐标 x={nx:.3f} y={ny:.3f}，'
            f'可靠性{quality}{cause}。该坐标只是提示，不是结论。'
            '请看整只鸟确认个体，再选合适的落点。')


def public_candidate(candidate):
    if candidate is None:
        return None
    seat = candidate.get('seat')
    return {
        'available': bool(candidate.get('available')),
        'reliable': bool(candidate.get('reliable')),
        'seat': [float(seat[0]), float(seat[1])] if seat else None,
        'score': None if candidate.get('score') is None else float(candidate['score']),
        'issues': list(candidate.get('issues') or []),
        'norm': list(candidate['norm']) if candidate.get('norm') else None,
        'givenToModel': bool(candidate.get('givenToModel')),
    }


def call_record(agent, model, mode, frames, candidate, model_out):
    record = {
        'called': model_out is not None,
        'agent': agent or '',
        'model': model or '',
        'mode': mode,
        'frames': [int(frame) for frame in frames],
        'candidateGiven': bool(candidate and candidate.get('givenToModel')),
    }
    if model_out is not None:
        for key, field in (('region', 'modelRegion'), ('target', 'modelTarget'),
                           ('x', 'modelX'), ('y', 'modelY'), ('where', 'modelWhere')):
            if key in model_out and model_out[key] is not None:
                value = model_out[key]
                record[field] = float(value) if isinstance(value, (int, float)) else value
    return record


def finish_visual(result, data, agent_name, model, mode, frames, candidate=None):
    """Attach the call record. The seat already written by the model path stays put."""
    result = dict(result)
    placed = result.pop('_candidate', None)
    model_out = result.pop('_model', None)
    if not isinstance(data, dict) or 'headTemplate' not in data:
        return result
    use = data.get('headTemplate') is True
    chosen = placed if use and placed is not None else (candidate if use else None)
    traced = dict(result)
    traced['vision'] = call_record(agent_name, model, mode, frames, chosen, model_out)
    if use and chosen is not None:
        traced['headCandidate'] = public_candidate(chosen)
    return traced
