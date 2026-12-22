"""Template candidates stay hints. No model calls and no batch database writes."""
from pathlib import Path
from unittest.mock import patch

import numpy as np

from head_template import (
    candidate_note, finish_visual, match_head, place_candidate)
from visual_agent import batch_prompt, judge, review, single_prompt

ROOT = Path(__file__).resolve().parent


def lattice():
    return dict(status='成功', cropBox=[10, 20, 110, 80], matrix=[[1, 0, 10], [0, 1, 20]],
                size=[100, 60], seat=[40, 50], partial=False, present=True, reason='本机')


def test_template_follows_previous_point_beyond_first_search_window():
    box = (0, 0, 220, 220)
    pattern = np.random.default_rng(12).integers(0, 256, (30, 30, 3), dtype=np.uint8)

    def frame(x):
        image = np.full((220, 220, 3), 140, dtype=np.uint8)
        image[95:125, x-15:x+15] = pattern
        return image

    first = frame(110)
    previous, seat = first, [110, 110]
    for x in (128, 146, 164):
        current = frame(x)
        result = match_head(previous, box, seat, current, box)
        assert result['seat'] == [x, 110] and result['score'] == 1
        previous, seat = current, result['seat']
    assert not match_head(first, box, [110, 110], previous, box)['available']


def test_template_failure_stays_out_of_prompt_and_does_not_seed_next_frame():
    box = (0, 0, 220, 220)
    rng = np.random.default_rng(7)
    previous = rng.integers(0, 255, (220, 220, 3), dtype=np.uint8)
    current = np.full_like(previous, 128)
    candidate = match_head(previous, box, [110, 110], current, box)
    assert candidate['seat'] is None and candidate['issues'] == ['匹配分数低']
    assert not place_candidate(candidate, (0, 0, 220, 220))['givenToModel']
    assert match_head(current, box, candidate['seat'], previous, box)['seat'] is None


def test_local_only_rejects_distinct_equal_peaks():
    box = (0, 0, 220, 220)
    patch = np.random.default_rng(25).integers(0, 256, (30, 30, 3), dtype=np.uint8)
    reference = np.full((220, 220, 3), 140, dtype=np.uint8)
    reference[95:125, 95:125] = patch
    current = np.full_like(reference, 140)
    current[95:125, 73:103] = patch
    current[95:125, 117:147] = patch
    assert match_head(reference, box, [110,110], current, box)['available']
    local = match_head(reference, box, [110,110], current, box, reject_ambiguous=True)
    assert local['seat'] is None and local['issues'] == ['多个相近匹配峰']


def test_prompt_is_unchanged_until_a_candidate_is_supplied():
    assert single_prompt() == single_prompt(None)
    assert '模板' not in single_prompt()
    baseline = batch_prompt(2)
    assert batch_prompt(2, None) == baseline
    for prompt in (single_prompt(), baseline):
        assert '整只鸟' in prompt and '可见身体的中心' in prompt
        assert '外观和相对位置' in prompt and '跨帧位移' in prompt
    assert '倒数第二张整图' in single_prompt()
    missing = dict(available=False, reliable=False, seat=None, issues=['遮挡'], norm=None, givenToModel=False)
    hint = dict(available=True, reliable=False, seat=[12, 22], score=.6, issues=['模糊'],
                norm=[0.2, 0.3], givenToModel=True)
    text = batch_prompt(2, [missing, hint])
    assert text.startswith(baseline)
    assert batch_prompt(2, [missing, missing]) == baseline
    assert '第1张' not in text and '第2张' in text and '不是结论' in text
    assert candidate_note(missing, '第1张') == ''
    assert 'x=0.200' in candidate_note(hint, '最后一格') and '可靠性不足' in candidate_note(hint, '最后一格')
    sure = dict(hint, reliable=True, issues=[])
    assert '可靠性较高' in candidate_note(sure, '最后一格') and '不是结论' in candidate_note(sure, '最后一格')


def test_single_model_and_candidate_use_the_same_full_context_coordinates():
    rgb = np.zeros((500, 700, 3), dtype=np.uint8)
    rect = [100, 100, 400, 300]
    result = dict(matrix=[[1, 0, 100], [0, 1, 100]])
    candidate = dict(available=True, reliable=True, seat=[312, 260], score=.8, issues=[])
    point = [315, 263]

    def infer(images, prompt, agent, model):
        width, height = images[-2].size
        assert (width, height) == (472, 372)
        assert '倒数第二张整图' in prompt and '可见身体的中心' in prompt
        assert 'x=0.525 y=0.527' in prompt
        return dict(region='aligned', target='visible', x=(point[0]-64)/width,
                    y=(point[1]-64)/height, reason='根据身体轮廓确认')

    with patch('visual_agent.infer', side_effect=infer):
        reviewed = review(rgb, rect, [200,150], rgb, result, candidate=candidate, trace=True)
    assert reviewed['status'] == '成功'
    assert np.allclose(reviewed['seat'], point)


def test_single_large_movement_requires_a_second_confirmation():
    rgb = np.zeros((500, 700, 3), dtype=np.uint8)
    rect = [100, 100, 400, 300]
    result = dict(matrix=[[1, 0, 100], [0, 1, 100]])
    point = dict(region='aligned', target='visible', x=.72, y=.5, reason='体态连续')
    uncertain = dict(point, target='uncertain', reason='无法区分邻鸟')
    for confirmation, status in ((point, '成功'), (uncertain, '待人工确认')):
        with patch('visual_agent.infer', side_effect=[point, confirmation]) as infer:
            reviewed = review(rgb, rect, [200, 150], rgb, result)
        assert infer.call_count == 2 and reviewed['status'] == status
        assert '整鸟复核' in reviewed['reason']


def test_model_point_stays_final_and_legacy_clients_stay_bare():
    action, result = judge(
        lattice(), dict(region='aligned', target='visible', x=.25, y=.4, reason='模型看到头'),
        [30, 30], 'Cursor')
    assert action == 'ok'
    raw = dict(available=True, reliable=True, seat=[12, 22], score=.86, issues=[], norm=None, givenToModel=False)
    cand = place_candidate(raw, (10, 20, 100, 60))
    model = dict(region='aligned', target='visible', x=.25, y=.4)
    traced = finish_visual(dict(result, _model=model), {'headTemplate': True}, 'Cursor', 'fake-model',
                           'batch', [1, 2, 3], cand)
    assert traced['seat'] == result['seat']
    assert traced['seat'] != cand['seat']
    assert traced['headCandidate']['seat'] == [12, 22]
    assert traced['headCandidate']['norm'] == cand['norm']
    assert traced['headCandidate']['givenToModel'] is True
    assert traced['vision'] == dict(called=True, agent='Cursor', model='fake-model', mode='batch',
                                    frames=[1, 2, 3], candidateGiven=True, modelRegion='aligned',
                                    modelTarget='visible', modelX=.25, modelY=.4)
    assert '_model' not in traced and '_candidate' not in traced
    off = finish_visual(dict(result, _model=model), {'headTemplate': False}, 'Cursor', 'fake-model',
                        'single', [4], cand)
    assert 'headCandidate' not in off and off['vision']['called'] is True and off['vision']['candidateGiven'] is False
    assert off['seat'] == result['seat']
    legacy = finish_visual(dict(result, _model=model, _candidate=cand), {}, 'Cursor', 'fake-model', 'single', [4], cand)
    assert 'vision' not in legacy and 'headCandidate' not in legacy and '_model' not in legacy
    assert legacy['seat'] == result['seat']
    missed = finish_visual(dict(status='模糊', reason='糊了'), {'headTemplate': True}, '', '', 'batch', [8], None)
    assert missed['vision']['called'] is False and 'headCandidate' not in missed


def test_ui_names_the_switch_and_leaves_it_off():
    html = (ROOT / 'static' / 'index.html').read_text()
    css = (ROOT / 'static' / 'workspace.css').read_text()
    choices = html.split('<fieldset id="trackingModes"', 1)[1].split('</fieldset>', 1)[0]
    assert choices.count('type="radio" name="trackingMode"') == 3
    assert choices.index('纯模板匹配') < choices.index('纯 AI') < choices.index('AI + 模板')
    assert 'value="ai" checked' in choices
    assert "headTemplate:mode==='hybrid'" in html
    assert "seat:reference.seat,templateOnly:true" in html
    assert "$('visionSettings').hidden=mode==='template'" in html
    assert "localStorage.getItem('flock-head-template')==='1'" in html
    assert 'label.check' in css
    app = (ROOT / 'app.py').read_text()
    assert "candidate=candidate,trace='headTemplate' in data" in app
    assert "notes=[step['candidate'] for step in asks] if use_template else None" in app
    assert 'finish_visual(' in app


if __name__ == '__main__':
    for name, fn in list(globals().items()):
        if name.startswith('test_'):
            fn()
    print('ok')
