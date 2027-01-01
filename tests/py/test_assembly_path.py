"""D 线：装配顺序（assembly_path.py、model3d.assembly_steps）。运行：.venv/bin/python tests/py/test_assembly_path.py

拼得上不等于装得进去。验的是：
  1. 有手写配方的 5 个模型、几个结构不同的模型：每块板都排进顺序里，按顺序从远处直线移进来，一路上不碰已经装好的板（换一套更密的取样重放核对）；
  2. 第一块是底板；步骤说明是中文，说得清哪块、从哪个方向；
  3. 装不进去的设计要报出来：一块板上的半槽有的朝上开、有的朝下开，怎么也插不进去；
  4. 散放的板（没和别的板挨着）不算在顺序里；两件东西分开排；
  5. 结果可重复。
"""
import os
import sys

import numpy as np

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')
sys.path[:0] = [ROOT, os.path.join(ROOT, 'scripts', 'assembly_lab')]
import assembler  # noqa: E402
import assembly_path  # noqa: E402
import backend  # noqa: E402
import model3d  # noqa: E402

api = backend.Api()


def replay(r, q):
    """按步骤重放：返回碰到的 [(步骤, 板, 板)]。"""
    ps = [p for p in r['parts'] if p.get('id') != 'reference']
    at = {p['id']: i for i, p in enumerate(ps)}
    used = [at[i] for s in q['steps'] for i in s['parts']]
    plates = {i: assembler.Plate(ps[i]['outer'], ps[i]['holes'], r['thickness'], i) for i in used}
    poses = {i: model3d._np_matrix(ps[i]['matrix']) for i in used}
    bad = []
    for g in sorted({s['group'] for s in q['steps']}):
        bad += assembly_path.verify(plates, poses, [{'parts': [at[i] for i in s['parts']], 'dir': s['dir']} for s in q['steps'] if s['group'] == g])
    return bad


# 1) + 2)
for name in ('ABox', 'ClosedBox', 'UniversalBox', 'BasedBox', 'TypeTray', 'BirdHouse', 'StorageShelf', 'DiceTower', 'RegularBox', 'TrayInsert'):
    r = api.get_model(name, {})
    q = api.assembly_steps(r['token'])
    placed = [p['id'] for p in r['parts'] if model3d._is_placed(p)]
    order = [i for s in q['steps'] for i in s['parts']]
    assert not q.get('error') and not q['stuck'], (name, q.get('error') or q['stuck'])
    assert sorted(order) == sorted(placed), (name, '每块板都要排进顺序里，而且只排一次', len(order), len(placed))
    assert not replay(r, q), (name, '按顺序装的时候碰到了', replay(r, q))
    assert q['steps'][0]['dir'] is None and q['steps'][0]['text'].startswith('先放「'), q['steps'][0]
    assert all(s['dir'] is not None and s['text'].endswith('装进去') and s['dist'] >= 0 for s in q['steps'][1:]), name
    assert all(any('一' <= c <= '鿿' for c in s['text'].split('」')[0]) for s in q['steps']), (name, [s['text'] for s in q['steps']])
r = api.get_model('ABox', {})
q = api.assembly_steps(r['token'])
assert q['steps'][0]['parts'] == ['bottom'], q['steps'][0]
assert assembly_path.direction_name([0, 0, -1]) == '从上往下' and assembly_path.direction_name([0, 1, 0]) == '从前往后'

# 3) 两横两竖的格架：横板都开上槽、竖板都开下槽，能装；改成「0 压 2、2 压 1、1 压 3、3 压 0」转圈互相压着，哪块都插不进去
t = 3.0


def rib(L, H, slots):
    """长 L 高 H 的板，slots：[(x, 从上开？)]，开到半高。"""
    up = sorted(x for x, top in slots if top)
    dn = sorted(x for x, top in slots if not top)
    pts = [[0, 0]]
    for x in dn:
        pts += [[x, 0], [x, H / 2], [x + t, H / 2], [x + t, 0]]
    pts += [[L, 0], [L, H]]
    for x in reversed(up):
        pts += [[x + t, H], [x + t, H / 2], [x, H / 2], [x, H]]
    return {'outer': pts + [[0, H]], 'holes': []}


def pose(ax, at):
    """板立着：ax=0 沿 x 方向放、y=at；ax=1 沿 y 方向放、x=at。"""
    M = np.eye(4)
    M[:3, :3] = np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]]) if ax == 0 else np.array([[0, 0, 1], [1, 0, 0], [0, 1, 0]])
    M[:3, 3] = [0, at + t, 0] if ax == 0 else [at, 0, 0]
    return M


for mixed in (False, True):
    parts = ([rib(100, 40, s) for s in ([(30, False), (60, True)], [(30, True), (60, False)], [(30, True), (60, False)], [(30, False), (60, True)])] if mixed
             else [rib(100, 40, [(30, True), (60, True)])] * 2 + [rib(100, 40, [(30, False), (60, False)])] * 2)
    poses = {0: pose(0, 30), 1: pose(0, 60), 2: pose(1, 30), 3: pose(1, 60)}
    pl = [assembler.Plate(p['outer'], p['holes'], t, i) for i, p in enumerate(parts)]
    pen = max(float(assembler.pair_eval_many(pl[i], poses[i], pl[j], poses[j][None])[0][0]) for i in range(4) for j in range(i))
    assert pen < 0.01, ('这套板本身应该是严丝合缝的', mixed, pen)
    q = assembly_path.plan(parts, t, poses)
    assert bool(q['stuck']) == mixed, (mixed, q)

# 4) 散放的板不算；两件分开排
r = api.get_model('TwoPiece', {})
q = api.assembly_steps(r['token'])
assert q['groups'] == 2 and {s['group'] for s in q['steps']} == {0, 1} and sum(s['dir'] is None for s in q['steps']) == 2, q['groups']
flat = {p['id']: p['matrix'] for p in r['parts']}
n = 0
for p in r['parts']:                                     # 全部平放散开
    flat[p['id']] = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 400.0 * n, 0, 0, 1]
    n += 1
q = api.assembly_steps(r['token'], flat)
assert q['steps'] == [] and q['stuck'] == [], q

# 5)
r = api.get_model('StorageShelf', {})
assert api.assembly_steps(r['token']) == api.assembly_steps(r['token'])
assert 'error' in api.assembly_steps('没有这个模型')

print('PASS test_assembly_path：10 个模型每块板都排进顺序、按顺序装零碰撞、从底板开始、说明是中文；半槽有上有下的格架报「装不进去」；散放的不算；两件分开排；可重复')
