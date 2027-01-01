"""弯板装配（assembly_bend.py）：带活铰链的板沿端板的圆角弯起来，再接上别的板。运行：.venv/bin/python tests/py/test_bend.py

验的是：
  1. 快速建模里 12 个带活铰链的模型（默认参数）都拼上、零穿透；随机尺寸的题按 bend_exam 的标准「拼对」（拐的角度、端板对齐、首尾相接，不看卡榫）；
  2. 导入的图纸没有任何记录、只有切缝（画成线，或者画成细长的孔）也认得出来、弯得起来；
  3. 装配顺序说「弯起来…套上去」；没有端板可以贴的弯板说清原因；
  4. 轮廓分几截画的板（h 边的圆角板、餐具篮的中间隔板）清单里是整块板（修之前只剩插孔 / 提手孔）；
  5. 弯法存成 JSON 再读回来，弯出来的样子不变；平的板和以前一样算穿透。
"""
import contextlib
import copy
import io
import os
import sys

import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path[:0] = [ROOT, os.path.join(ROOT, 'scripts', 'assembly_lab')]
import assembly_bend  # noqa: E402
import backend  # noqa: E402
import bend_exam  # noqa: E402
import model3d  # noqa: E402

api = backend.Api()


def model(name, **prm):
    with contextlib.redirect_stdout(io.StringIO()):
        r = api.get_model(name, {k: str(v) for k, v in prm.items()})
    assert 'parts' in r, (name, r)
    return r, [p for p in r['parts'] if p.get('id') != 'reference' and p.get('label') != '校准尺']


# 1) 默认参数：12 个模型
MODELS = {'RoundedBox': (3, 1), 'UBox': (3, 1), 'HeartBox': (4, 2), 'FlexBox': (3, 1), 'FlexBox2': (5, 1), 'FlexBox3': (8, 1), 'FlexBox4': (4, 1), 'FlexBox5': (3, 1),
          'DoubleFlexDoorBox': (3, 1), 'RoundedRegularBox': (7, 5), 'Shoe': (6, 1), 'FlexBook': (6, 1)}
keep = {}
for name, (n, nb) in MODELS.items():
    r, ps = model(name)
    on = [p for p in ps if model3d._is_placed(p)]
    bent = [p for p in on if p.get('bend')]
    assert r['assembled'] and len(on) == n and len(bent) == nb, (name, len(on), len(bent))
    rep = model3d.pose_report(copy.deepcopy(ps), r['thickness'], {}, [p['id'] for p in on])
    assert not any(v['collide'] for v in rep.values()), (name, rep)
    assert all(v['touch'] for v in rep.values()), (name, '有板没挨着别的板', rep)
    keep[name] = (r, ps)

jobs = [(n, s, bare) for n in MODELS for s, bare in ((900, False), (901, True))]      # True：当成导入的图纸，只有轮廓和切缝
res = [bend_exam.one(j) for j in jobs]
res = [q for q in res if 'error' not in q]
right, bite = [q for q in res if q['right']], [q for q in res if q['bite']]
assert len(res) >= 22 and len(right) >= len(res) - 1 and len(bite) >= len(res) - 2, [(q['name'], q['seed'], q['why'], q['open']) for q in res if not (q['right'] and q['bite'])]


# 2) 只有切缝、没有记录的图纸
def bare(ps, as_holes=False):
    out = []
    for p in ps:
        q = {'id': p['id'], 'name': p['name'], 'outer': p['outer'], 'holes': [list(h) for h in p['holes']], 'lines': p['lines'], 'matrix': p['matrix'], 'bbox': p['bbox']}
        if as_holes and len(p['lines']) > 10:                # 有的软件把切缝画成 0.2 mm 宽的细长孔
            q['lines'] = []
            for (x0, y0), (x1, y1) in p['lines']:
                d = np.array([x1 - x0, y1 - y0])
                e = np.array([-d[1], d[0]]) / np.hypot(*d) * 0.1
                q['holes'].append([[x0 - e[0], y0 - e[1]], [x1 - e[0], y1 - e[1]], [x1 + e[0], y1 + e[1]], [x0 + e[0], y0 + e[1]]])
        out.append(q)
    return out


for name, (n, nb) in MODELS.items():
    r, ps = keep[name]
    for holes in (False, True) if name in ('RoundedBox', 'UBox', 'Shoe') else (False,):
        q = model3d.free_assembly(bare(ps, holes), r['thickness'])
        assert len(q['poses']) == n and len(q['bends']) == nb and q['reason'] is None, (name, holes, len(q['poses']), list(q['bends']), q['reason'])
        rep = model3d.pose_report(bare(ps), r['thickness'], q['poses'], list(q['poses']), q['bends'])
        assert not any(v['collide'] for v in rep.values()), (name, holes, rep)
        wide = model3d.free_assembly(bare(ps), r['thickness'], wide=12)
        assert set(wide['pieces']) == set(wide['bends']) and all(len(v) > 3 for v in wide['pieces'].values()), name

# 切缝的范围：和生成器的记录差不到一格
for name, (r, ps) in keep.items():
    for p in ps:
        a, b = assembly_bend.zones(p, r['thickness']), assembly_bend.zones({**p, 'joints': []}, r['thickness'])
        assert bool(a) == bool(b), (name, p['id'])
        if a:
            assert len(a[1]) == len(b[1]) and np.abs(np.array(a[1]) - np.array(b[1])).max() < 1.0 and abs(abs(float(a[0] @ b[0])) - 1) < 1e-6, (name, p['id'], a, b)

# 3) 装配顺序、说清原因
r, ps = model('RoundedBox')
steps = [s['text'] for s in api.assembly_steps(r['token'], {}, None, [p['id'] for p in ps])['steps']]
assert len(steps) == 3 and steps[0] == '先放「底板」' and '「弯板」弯起来，从上往下套上去' in steps, steps
wall = next(p for p in bare(ps) if len(p['lines']) > 10)
q = model3d.free_assembly([wall, {**wall, 'id': 'again'}], r['thickness'])
assert not q['poses'] and '活铰链' in q['reason'] and '加工作业' in q['reason'], q['reason']

# 4) 轮廓分几截画的板
r, ps = model('RoundedBox', edge_style='h', top='closed')
size = sorted(tuple(round(p['bbox'][k + 2] - p['bbox'][k]) for k in (0, 1)) for p in ps)
assert [p['id'] for p in ps] == ['part-1', 'part-2', 'part-3'] and size[0] == size[1] and min(size[0]) > 90, [(p['id'], p['bbox']) for p in ps]
assert sum(model3d._is_placed(p) for p in ps) == 3 and sum(bool(p.get('bend')) for p in ps) == 1
r, ps = model('Silverware')
mid = next(p for p in ps if p['id'] == 'part-1003')
assert len(ps) == 6 and len(mid['holes']) == 25 and mid['bbox'][2] - mid['bbox'][0] > 250, (len(ps), mid['bbox'], len(mid['holes']))
assert not r['assembled']                                   # 上游图纸侧壁的插孔低了 3 mm，隔板插不进去：保持平铺

# 5) 弯法存成 JSON 再读回来
p = next(q for q in keep['HeartBox'][1] if q.get('bend'))
b = model3d._bend_in(p['bend'])
again = model3d._bend_in(model3d._bend_out(b))
M = model3d._np_matrix(p['matrix'])
one, two = (assembly_bend.pieces(p, M, x, 3.0) for x in (b, again))
assert len(one) == len(two) > 20 and max(np.abs(x[2] - y[2]).max() for x, y in zip(one, two)) < 1e-3
assert abs(sum(abs(model3d._area(x[0])) - sum(abs(model3d._area(h)) for h in x[1]) for x in one)
           - (abs(model3d._area(p['outer'])) - sum(abs(model3d._area(h)) for h in p['holes']))) < 1.0          # 一片片加起来还是整块板
assert model3d._bend_in({'axis': [1, 0], 's': [0], 'm': []}) is None and model3d._bend_in(None) is None

print(f'PASS test_bend：12 个带活铰链的模型都弯起来、零穿透；随机尺寸 {len(res)} 题拼对 {len(right)}、能咬合 {len(bite)}；只有切缝的图纸也行；装配顺序、原因、分截画的轮廓、弯法存取')
