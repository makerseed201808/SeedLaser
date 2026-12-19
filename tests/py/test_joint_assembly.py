"""D 线 D3 / D4：按卡榫边配对自动装配（assembly.py）。运行：.venv/bin/python tests/py/test_joint_assembly.py

验的是：
  1. 5 个手写配方的模型结果不变（配方优先）；
  2. 不看配方、只按边配对从头摆这 5 个模型，摆出来的和配方是同一个盒子（每两块板中心的距离都相同）；
  3. 一个模型拼成两组（TwoPiece：盒身 + 盒盖）；带隔板的（CompartmentBox、WallTypeTray）；
  4. 带活铰链的板不参与（圆角盒子保持平铺）；人工否掉的模型（JOINT_DENY）保持平铺；
  5. 板的 id、名字、mirror 不因为按边配对而改变（已保存的项目按 id 存开孔 / 文字，导出按 mirror 翻面）；
  6. 同一个模型算两次结果相同；摆好的板零穿透。
"""
import copy
import itertools
import os
import sys

import numpy as np

ROOT = os.path.join(os.path.dirname(__file__), '..', '..')
sys.path.insert(0, ROOT)
import assembly  # noqa: E402
import backend  # noqa: E402
import model3d  # noqa: E402

api = backend.Api()


def model(name):
    r = api.get_model(name, {})
    assert 'parts' in r, (name, r)
    return r


def real(r):
    return [p for p in r['parts'] if p.get('id') != 'reference']


def center(p, M, t):
    x0, y0, x1, y1 = p['bbox']
    return (M @ np.array([(x0 + x1) / 2, (y0 + y1) / 2, t / 2, 1.0]))[:3]


def dists(ps, mats, t):
    cs = [center(p, M, t) for p, M in zip(ps, mats)]
    return sorted(round(float(np.linalg.norm(a - b)), 2) for a, b in itertools.combinations(cs, 2))


def no_collision(r):
    ps = real(r)
    ids = [p['id'] for p in ps if model3d._is_placed(p)]
    rep = model3d.pose_report(copy.deepcopy(ps), r['thickness'], {}, ids)
    return not any(v['collide'] for v in rep.values())


# 1) + 2) 配方模型
for name in ('ABox', 'ClosedBox', 'UniversalBox', 'BasedBox', 'TypeTray'):
    r = model(name)
    t = r['thickness']
    ps = real(r)
    assert r['assembled'] and not r.get('auto'), name
    assert all(model3d._is_placed(p) for p in ps), (name, '配方模型应该全部摆上')
    for p in ps:
        if p.get('face'):
            assert p['matrix'] == model3d._face_matrix(p['face'], *r['dims']), (name, p['id'], '配方的位置被改了')
    recipe = dists(ps, [model3d._np_matrix(p['matrix']) for p in ps], t)
    fresh = [{k: v for k, v in p.items() if k not in ('face', 'joined', 'matrix')} for p in copy.deepcopy(ps)]
    res = assembly.solve(fresh, t, model3d._Solid, None)
    assert res is not None and res['groups'] == 1, (name, res and res['groups'])
    assert len(res['placed']) == len(ps), (name, '按边配对应该把全部板摆上', len(res['placed']), len(ps))
    got = dists(ps, [res['placed'][i] for i in range(len(ps))], t)
    assert len(got) == len(recipe) and max(abs(a - b) for a, b in zip(got, recipe)) <= 0.05, \
        (name, '按边配对摆出来的和配方不是同一个盒子', got[:6], recipe[:6])

# 3) 两组；隔板
r = model('TwoPiece')
assert r.get('joint') == 'full' and r['joint_groups'] == 2 and r['placed'] == 10 and r['floating'] == 0, \
    {k: v for k, v in r.items() if k != 'parts'}
assert no_collision(r)
for name, n in (('CompartmentBox', 9), ('WallTypeTray', 9), ('SmallPartsTray2', 15), ('StorageShelf', 8), ('DrillBox', 7)):
    r = model(name)
    assert r.get('joint') == 'full' and r['placed'] >= n, (name, {k: v for k, v in r.items() if k != 'parts'})
    assert no_collision(r), name
    # 每块摆上的板至少和两块别的板对上（只靠一条边连着的不算数），所以配对数不少于板数
    assert r['joint_pairs'] >= r['placed'], (name, r['joint_pairs'], r['placed'])

# 4) 活铰链；人工否掉的
for name in ('RoundedBox', 'FlexBox', 'UBox'):
    r = model(name)
    assert not r['assembled'], (name, '带活铰链的盒子现在应该保持平铺')
r = model('BreadBox')
assert not any(model3d._is_placed(p) and any(j['k'] == 'X' for j in p['joints']) for p in real(r)), '带活铰链的板不能摆上'
for name in model3d.JOINT_DENY:
    assert not model(name).get('joint'), name

# 5) id 不变：把按边配对关掉算一遍，id、名字、mirror（开孔 / 文字按哪一面算）和开着时一样
names = ('OpenBox', 'CardBox', 'DrillBox', 'ABox', 'Castle', 'TwoPiece', 'BinTray', 'DiceTower', 'StorageShelf')
on = {n: [(p['id'], p['name'], p['mirror']) for p in model(n)['parts']] for n in names}
orig = model3d._attach_by_joints
model3d._attach_by_joints = lambda parts, summary: summary
try:
    off = {n: [(p['id'], p['name'], p['mirror']) for p in model(n)['parts']] for n in names}
finally:
    model3d._attach_by_joints = orig
assert on == off, [n for n in names if on[n] != off[n]]
for n in names:
    ids = [i for i, _n, _m in on[n]]
    assert len(ids) == len(set(ids)), (n, 'id 重复')

# 6) 两次结果相同
a, b = model('CompartmentBox'), model('CompartmentBox')
assert [p['matrix'] for p in a['parts']] == [p['matrix'] for p in b['parts']]

print('PASS test_joint_assembly：5 个配方模型结果不变，按边配对从头摆出来的和配方是同一个盒子；TwoPiece 拼成两组；'
      '隔板模型全部对上；活铰链板和否掉的模型保持平铺；板的 id 不变；结果可重复')
