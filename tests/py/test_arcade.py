"""街机游戏机（Arcade）：上游图纸的侧板修正 + 自动装配。运行：.venv/bin/python tests/py/test_arcade.py

  1. 上游 Arcade.side() 多画了一圈比外形缩进 10 mm 的切割线（upstream_fixes.py）：侧板会被切成一个框，100 多个插孔全在掉下来的那块上。
     修正后侧板没有大孔，插孔都在侧板上（零件和导出的图纸出自同一次出图）。
  2. 自动装配：从侧板起步（板中间的孔排多，最能定住整体），两块侧板、底板和 7 块带卡榫的墙板都装上，
     每块墙板两头都插进两块侧板的孔里，零穿透。中间那块大后板四边都是平边，没有卡榫，留在台面上。
用户 2027-01-02 反馈「游戏机的自动装配还是不行」：3D 编辑器里侧板只剩一圈细框，点「一键装配」板还是散的。
"""
import copy
import os
import sys

import numpy as np

ROOT = os.path.join(os.path.dirname(__file__), '..', '..')
sys.path.insert(0, ROOT)
import assembler  # noqa: E402
import backend  # noqa: E402
import model3d  # noqa: E402

api = backend.Api()


def area(r):
    x, y = np.asarray(r, float).T
    return abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))) / 2


r = api.get_model('Arcade', {})
t = r['thickness']
real = [p for p in r['parts'] if p.get('id') != 'reference']
assert len(real) == 12, len(real)
sides = [p for p in real if len(p.get('holes') or []) > 50]

# 1) 侧板：没有占大半块板的「孔」，插孔都在
assert len(sides) == 2, [(p['id'], len(p.get('holes') or [])) for p in real]
for p in sides:
    big = max(area(h) for h in p['holes']) / area(p['outer'])
    assert big < 0.01, (p['id'], f'最大的孔占侧板 {big:.0%}：上游那圈辅助线又回来了')
# 2) 自动装配
assert 'Arcade' not in model3d.JOINT_DENY
assert r.get('assembled') and r.get('joint') == 'full', {k: r.get(k) for k in ('assembled', 'joint', 'placed')}
placed = [p for p in real if model3d._is_placed(p)]
pid = {p['id'] for p in placed}
assert all(p['id'] in pid for p in sides), '两块侧板都要装上'
walls = [p for p in real if p not in sides and len(p.get('outer') or []) > 8 and p['id'] in pid]
assert len(placed) >= 10 and len(walls) >= 8, (len(placed), sorted(pid))

M = {p['id']: model3d._np_matrix(p['matrix']) for p in placed}
pl = {p['id']: assembler.Plate(p['outer'], p.get('holes'), t) for p in placed}
for w in walls:
    for s in sides:
        pen, cnt, _mis, _la, _lb = assembler.pair_eval_many(pl[s['id']], M[s['id']], pl[w['id']], M[w['id']][None])
        assert cnt[0] >= 4 and pen[0] <= 0.7, (w['id'], s['id'], int(cnt[0]), float(pen[0]), '墙板要两头都插进侧板的孔里')
rep = model3d.pose_report(copy.deepcopy(real), t, {}, sorted(pid))
assert not any(v['collide'] for v in rep.values()), {k: v['collide'] for k, v in rep.items() if v['collide']}
# 两块侧板平行、隔开的距离 = 墙板宽度（450）+ 板厚
a, b = (M[s['id']] for s in sides)
assert abs(abs(float(a[:3, 2] @ b[:3, 2])) - 1) < 1e-6
gap = abs(float((b[:3, 3] - a[:3, 3]) @ a[:3, 2]))
assert abs(gap - (450 + t)) < 0.6 or abs(gap - (450 - t)) < 0.6 or abs(gap - 450) < 0.6, gap
print(f'PASS test_arcade：侧板没有那圈辅助线（{min(len(s["holes"]) for s in sides)} 个插孔都在）；'
      f'自动装配装上 {len(placed)} / 12 块（两块侧板、{len(walls)} 块墙板两头都插进侧板），零穿透')
