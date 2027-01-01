"""快速建模的自动装配（model3d.assemble → assembler.solve）。运行：.venv/bin/python tests/py/test_joint_assembly.py

验的是：
  1. 5 个手写配方的模型结果不变（配方优先）；
  2. 不看配方、只看轮廓从头拼这 5 个模型，拼出来的和配方是同一个盒子（每两块板中心的距离都相同）；
  3. 一个模型拼成两件（TwoPiece：盒身 + 盒盖）；带隔板的（CompartmentBox、WallTypeTray）；
  4. 带活铰链的板弯起来装（细节在 test_bend）；没有圆角可以贴的弯板（BreadBox 的卷帘门）不硬摆；人工否掉的模型（JOINT_DENY）保持平铺；
  5. 板的 id、mirror 不因为自动装配而改变（已保存的项目按 id 存开孔 / 文字，导出按 mirror 翻面）；
     没有自己名字的板按拼好的位置起名（底板、左侧板……），生成器给了名字的不动；
  6. 同一个模型算两次结果相同；摆好的板零穿透；
  7. 对照成品照片确认过的几处：Castle 的塔立着、BinTray 的底板在最下面、CoinDisplay 的架子在盒子里面、
     DrillBox 开口朝上、SBCMicroRack 立着、ElectronicsBox 四角的三角板都装上。
"""
import copy
import itertools
import os
import sys

import numpy as np

ROOT = os.path.join(os.path.dirname(__file__), '..', '..')
sys.path.insert(0, ROOT)
import assembler  # noqa: E402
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
    fresh = [{'outer': p['outer'], 'holes': p['holes']} for p in ps]          # 只给轮廓：没有名字、没有卡榫记录
    res = assembler.solve(fresh, t)
    assert res is not None and len(res['groups']) == 1, (name, res and res['groups'])
    assert len(res['poses']) == len(ps), (name, '应该把全部板拼上', len(res['poses']), len(ps))
    got = dists(ps, [res['poses'][i] for i in range(len(ps))], t)
    assert len(got) == len(recipe) and max(abs(a - b) for a, b in zip(got, recipe)) <= 0.3, \
        (name, '只看轮廓拼出来的和配方不是同一个盒子', got[:6], recipe[:6])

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
    assert r['assembled'] and r['placed'] == 3 and sum(bool(p.get('bend')) for p in real(r)) == 1, (name, '带活铰链的侧壁应该弯起来装')
r = model('BreadBox')
assert r['assembled'] and not any(model3d._is_placed(p) and any(j['k'] == 'X' for j in p['joints']) for p in real(r)), '卷帘门没有卡榫，不能硬摆上'
for name in model3d.JOINT_DENY:
    assert not model(name).get('joint'), name

# 4a) 自由设计里拿到弯板盒子的图纸：一样弯起来装；少了端板就不硬拼，说清是因为活铰链
for name in ('RoundedBox', 'UBox', 'HeartBox'):
    r = model(name)
    q = model3d.free_assembly(real(r), r['thickness'])
    assert len(q['poses']) == len(real(r)) and q['bends'] and q['reason'] is None, (name, q['poses'].keys(), q['reason'])
r = model('HeartBox')
q = model3d.free_assembly([p for p in real(r) if p.get('bend')], r['thickness'])
assert not q['poses'] and len(q['flex']) == 2 and '活铰链' in q['reason'], (q['poses'].keys(), q['reason'])
# 只画了两块、别的还没画完：照样拼起来，并说还有几处没接上
r = model('ClosedBox')
two = [p for p in real(r) if p['id'] in ('bottom', 'front')]
q = model3d.free_assembly(two, r['thickness'])
assert len(q['poses']) == 2 and q['open'] >= 1 and q['reason'] is None, {k: v for k, v in q.items() if k != 'poses'}

# 4b) 摆正的朝向和并列摆法的取舍（对照 boxes.py 成品照片确认过的几个）
def placed_parts(r):
    return [p for p in real(r) if model3d._is_placed(p)]


def extent(r):
    t = r['thickness']
    pts = []
    for p in placed_parts(r):
        M = model3d._np_matrix(p['matrix'])
        x0, y0, x1, y1 = p['bbox']
        pts += [(M @ np.array([u, v, w, 1.0]))[:3] for u in (x0, x1) for v in (y0, y1) for w in (0.0, t)]
    pts = np.array(pts)
    return pts.max(0) - pts.min(0)


r = model('Castle')                      # 塔是立着的、垛口朝上：所有墙板的图纸上边都朝上
assert len(placed_parts(r)) == 6 and all(model3d._np_matrix(p['matrix'])[2, 1] > 0.99 for p in placed_parts(r)), \
    ('Castle 的塔和城墙应该立着', [(p['id'], model3d._np_matrix(p['matrix'])[:3, 1]) for p in placed_parts(r)])
r = model('BinTray')                     # 生成器标了 bottom 的板平躺在最下面
bt = [p for p in placed_parts(r) if (p.get('label') or '') == 'bottom']
assert bt and abs(abs(model3d._np_matrix(bt[0]['matrix'])[2, 2]) - 1) < 1e-6, 'BinTray 标了 bottom 的板应该平躺'
zs = [center(p, model3d._np_matrix(p['matrix']), r['thickness'])[2] for p in placed_parts(r)]
assert center(bt[0], model3d._np_matrix(bt[0]['matrix']), r['thickness'])[2] <= min(zs) + 1e-6, 'BinTray 的 bottom 应该在最下面'
r = model('CoinDisplay')                 # 托币的小架子装在盒子里面，不是贴在盒子外面
box = [p for p in placed_parts(r) if (p.get('label') or '').lower().startswith(('wall', 'top', 'bottom'))]
inner = [p for p in placed_parts(r) if (p.get('label') or '').lower().startswith('coin')]
assert len(box) == 6 and len(inner) >= 3, ([p.get('label') for p in placed_parts(r)])
cs = np.array([center(p, model3d._np_matrix(p['matrix']), r['thickness']) for p in box])
lo, hi = cs.min(0), cs.max(0)
for p in inner:
    c = center(p, model3d._np_matrix(p['matrix']), r['thickness'])
    assert (c > lo - 1e-6).all() and (c < hi + 1e-6).all(), ('CoinDisplay 的架子应该在盒子里面', p.get('label'), c, lo, hi)

r = model('DrillBox')                    # 长条托盘平放、开口朝上：最大的板平躺，最上面没有板盖着
e = extent(r)
assert e[2] < e[0] and e[2] < e[1], ('DrillBox 应该平放', e)
ps = placed_parts(r)
M = {p['id']: model3d._np_matrix(p['matrix']) for p in ps}
flat = [center(p, M[p['id']], r['thickness'])[2] for p in ps if abs(M[p['id']][2, 2]) > 0.99]
assert len(flat) == 3 and max(flat) < 0.8 * e[2], ('DrillBox 的两层孔板和底板平躺，顶上敞开', flat, e)
r = model('SBCMicroRack')                # 一层一层的架子：立着，层板平躺
e = extent(r)
assert e[2] > e[0] and e[2] > e[1], ('SBCMicroRack 应该立着', e)
r = model('ZBeam')                       # Z 形梁：两条边在两侧（拼成 U 形也卡得上，但不是 Z 形梁）
a, b = (center(p, model3d._np_matrix(p['matrix']), r['thickness']) for p in placed_parts(r) if p['id'] in ('part-1', 'part-3'))
c = next(center(p, model3d._np_matrix(p['matrix']), r['thickness']) for p in placed_parts(r) if p['id'] == 'part-2')
assert np.linalg.norm(a - b) > max(np.linalg.norm(a - c), np.linalg.norm(b - c)) * 1.3 and len(r['alts']) >= 1, ('ZBeam 应该是 Z 形', a, b, c)
r = model('ElectronicsBox')              # 一次画出来的 4 块三角板都在，而且都装上了
tri = [p for p in real(r) if len(p['outer']) < 30 and p['bbox'][2] - p['bbox'][0] < 30]
assert len(tri) == 4 and all(model3d._is_placed(p) for p in tri), [(p['id'], p['bbox'], model3d._is_placed(p)) for p in tri]

# 5) id 不变：把自动装配关掉算一遍，id、mirror（开孔 / 文字按哪一面算）和开着时一样
names = ('OpenBox', 'CardBox', 'DrillBox', 'ABox', 'Castle', 'TwoPiece', 'BinTray', 'DiceTower', 'StorageShelf', 'WallSlottedHolder')
on = {n: [(p['id'], p['mirror']) for p in model(n)['parts']] for n in names}
orig = model3d._attach_by_joints
model3d._attach_by_joints = lambda parts, summary, *a: summary
try:
    off = {n: [(p['id'], p['mirror']) for p in model(n)['parts']] for n in names}
finally:
    model3d._attach_by_joints = orig
assert on == off, [n for n in names if on[n] != off[n]]
for n in names:
    ids = [i for i, _m in on[n]]
    assert len(ids) == len(set(ids)), (n, 'id 重复')
# 名字：没有自己名字的按位置起（最下面平躺的那块叫底板），生成器给了名字的不动
r = model('BinTray')
assert any(p['name'] == '底板' for p in placed_parts(r)), [p['name'] for p in placed_parts(r)]
r = model('CoinDisplay')
assert {'CoinSide1', 'CoinSide2', 'CoinSide3'} <= {p['label'] for p in real(r)}

# 6) 两次结果相同
a, b = model('CompartmentBox'), model('CompartmentBox')
assert [p['matrix'] for p in a['parts']] == [p['matrix'] for p in b['parts']]

print('PASS test_joint_assembly：5 个配方模型结果不变，只看轮廓从头拼出来的和配方是同一个盒子；TwoPiece 拼成两件；'
      '隔板模型全部对上；活铰链板弯起来装，否掉的模型保持平铺；朝向和成品照片一致；板的 id 不变；结果可重复')
