"""Geometry and judgement rules for batched visual tracking. No model calls."""
import numpy as np

from visual_agent import judge, placed_box, seek_outside, shifted_rect, wide_bounds


def lattice():
    return dict(status='成功', cropBox=[10, 20, 110, 80], matrix=[[1, 0, 10], [0, 1, 20]],
                size=[100, 60], seat=[40, 50], partial=False, present=True, reason='本机')


def test_wide_bounds_expands_without_taking_the_frame():
    assert wide_bounds(100, 100, 200, 180, 1000, 800) == (0, 20, 300, 260)


def test_wide_bounds_refuses_the_whole_frame():
    assert wide_bounds(10, 10, 190, 190, 200, 200) == (10, 10, 190, 190)


def test_shifted_rect_keeps_the_seat():
    assert shifted_rect(40, 50, [30, 30], 100, 60, 1000, 800) == (10, 20, [30.0, 30.0], False)


def test_shifted_rect_clamps_and_keeps_the_bird_inside():
    nx, ny, local, clamped = shifted_rect(5, 50, [30, 30], 100, 60, 1000, 800)
    assert (nx, ny, clamped) == (0, 20, True)
    assert local[0] == 5
    assert 0 <= local[1] < 60


def test_visible_accepts_the_predicted_seat():
    action, result = judge(lattice(), dict(region='aligned', target='visible', x=.3, y=.5, reason='还在'),
                           [30, 30], 'Cursor')
    assert action == 'ok'
    assert result['status'] == '成功' and result['present'] is True
    assert abs(result['seat'][0] - 40) < 1e-6


def test_absent_asks_for_another_crop():
    action, _ = judge(lattice(), dict(region='aligned', target='absent', x=0, y=0, reason='空了'),
                      [30, 30], 'Cursor')
    assert action == 'miss'


def test_blur_continues():
    action, result = judge(lattice(), dict(region='blurred', target='uncertain', x=0, y=0, reason='糊'),
                           [30, 30], 'Cursor')
    assert action == 'ok' and result['status'] == '模糊'


def test_far_point_inside_the_box_stops_for_review():
    action, result = judge(lattice(), dict(region='aligned', target='visible', x=.95, y=.95, reason='偏了'),
                           [30, 30], 'Cursor')
    assert action == 'stop' and result['status'] == '待人工确认'


def test_no_wider_view_stops_without_a_model():
    current = np.zeros((200, 200, 3), dtype=np.uint8)
    anchor = np.zeros((220, 220, 3), dtype=np.uint8)
    placed = dict(lattice(), cropBox=[10, 10, 190, 190], matrix=[[1, 0, 10], [0, 1, 10]], size=[180, 180])
    action, result, moved = seek_outside(
        anchor, [10, 10, 180, 180], [20, 20], current, placed, 'cursor', 'unused', 'Cursor', '先前')
    assert action == 'stop' and result['present'] is False and moved is None
    assert '停止' in result['reason']


def test_placed_box_uses_the_anchor_size_when_scale_is_one():
    assert placed_box(lattice(), [30, 30])[:2] == (100, 60)


if __name__ == '__main__':
    for name, fn in list(globals().items()):
        if name.startswith('test_'):
            fn()
    print('ok')
