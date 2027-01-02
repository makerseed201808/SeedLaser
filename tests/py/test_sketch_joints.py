"""D 线 D9a：快速建模的模型给每块板带上「二维画板格式」的卡榫（part["sketch_joints"]），拼好的模型按 3D 位置配成对。
「放进设计」（D9b）把它们放进画板，连接清单、检查、按卡榫拼装就能用。
运行：.venv/bin/python tests/py/test_sketch_joints.py"""
import json
import math
import os
import sys
import time

ROOT = os.path.join(os.path.dirname(__file__), '..', '..')
sys.path.insert(0, ROOT)
import backend  # noqa: E402
import model3d  # noqa: E402

api = backend.Api()
MODELS = {}


def model(name):
    if name not in MODELS:
        MODELS[name] = api.get_model(name, {})
        assert 'parts' in MODELS[name], (name, MODELS[name])
    return MODELS[name]


def parts(name):
    return [p for p in model(name)['parts'] if p.get('id') != 'reference']


def sj(name):
    return [(p, j) for p in parts(name) for j in p.get('sketch_joints', [])]


def pairs(name):
    out = {}
    for p, j in sj(name):
        if 'pair' in j:
            out.setdefault(j['pair'], []).append((p, j))
    return out


def complement(iv, L):
    out, x = [], 0.0
    for s, e in iv:
        if s > x + 1e-6:
            out.append([x, s])
        x = e
    if L > x + 1e-6:
        out.append([x, L])
    return out


def same_iv(u, v, L):
    eq = lambda x, y: len(x) == len(y) and all(abs(a[0] - b[0]) < 0.02 and abs(a[1] - b[1]) < 0.02 for a, b in zip(x, y))  # noqa: E731
    return eq(u, v) or eq([[L - e, L - s] for s, e in reversed(u)], v)


def near_outline(p, q, tol=0.02):
    pts = p['outer']
    best = float('inf')
    for i in range(len(pts)):
        (x0, y0), (x1, y1) = pts[i], pts[(i + 1) % len(pts)]
        dx, dy = x1 - x0, y1 - y0
        L2 = dx * dx + dy * dy or 1e-12
        s = max(0.0, min(1.0, ((q[0] - x0) * dx + (q[1] - y0) * dy) / L2))
        best = min(best, math.hypot(x0 + s * dx - q[0], y0 + s * dy - q[1]))
    return best <= tol


def in_hole(p, q):
    return any(model3d._inside(q, h) for h in p.get('holes', []))


# 1) ClosedBox：12 条 A 边、12 条 B 边，配成 12 对，每对是 A ↔ B、一样长、齿位一致
cb = sj('ClosedBox')
assert sorted(j['type'] for _p, j in cb).count('a') == 12 and sorted(j['type'] for _p, j in cb).count('b') == 12, [j['type'] for _p, j in cb]
pc = pairs('ClosedBox')
assert len(pc) == 12, f'ClosedBox 应配成 12 对，实际 {len(pc)}'
for pair, ends in pc.items():
    assert len(ends) == 2 and sorted(j['type'] for _p, j in ends) == ['a', 'b'], (pair, ends)
    (p0, j0), (p1, j1) = ends
    assert p0['id'] != p1['id'] and abs(j0['L'] - j1['L']) < 0.01 and same_iv(j0['iv'], j1['iv'], j0['L']), (j0, j1)

# 2) 记下的齿和真的轮廓一致：A 边的 iv、B 边的 iv 补集，从底线往外凸一个板厚的角点都在轮廓上；底线上凹进去的角也在
for name in ('ClosedBox', 'ABox', 'TypeTray', 'UniversalBox'):
    n = 0
    for p, j in sj(name):
        if j['type'] not in ('a', 'b'):
            continue
        a, b, c = j['a'], j['b'], j['c']
        L = j['L']
        ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
        nx, ny = c[0] - a[0], c[1] - a[1]
        assert abs(math.hypot(nx, ny) - 1) < 1e-3 and abs(nx * ux + ny * uy) < 1e-3, ('c 应是 a + 单位法线', j)
        raised = j['iv'] if j['type'] == 'a' else complement(j['iv'], L)
        assert raised, j
        for s, e in raised:
            for x in (s, e):
                for d in (0.0, j['depth']):
                    if d == 0.0 and (x < 1e-6 or x > L - 1e-6):
                        continue            # 底线两头的点不一定有拐角
                    q = (a[0] + ux * x + nx * d, a[1] + uy * x + ny * d)
                    assert near_outline(p, q), (name, p['id'], j['type'], '齿的角点不在轮廓上', q)
                    n += 1
    assert n > 0, name

# 3) 插槽（T 型）：ABox 4 条插槽各配一条 A 边；每个齿的中点都落在板上的孔里
pa = pairs('ABox')
assert len(pa) == 8, f'ABox 应配成 8 对（4 对指接 + 4 对插槽），实际 {len(pa)}'
tee = [ends for ends in pa.values() if any(j['type'] == 'mortise' for _p, j in ends)]
assert len(tee) == 4, len(tee)
for ends in tee:
    assert sorted(j['type'] for _p, j in ends) == ['a', 'mortise'], ends
for p, j in sj('ABox'):
    if j['type'] == 'mortise':
        L = j['L']
        for s, e in j['iv']:
            m = (s + e) / 2
            q = (j['a'][0] + (j['b'][0] - j['a'][0]) * m / L, j['a'][1] + (j['b'][1] - j['a'][1]) * m / L)
            assert in_hole(p, q), ('插槽的齿位不在孔里', p['id'], q)

# 4) 有隔板的托盘、Arcade：拼上的板的边都配上了；没拼上的板不配对
tt = pairs('TypeTray')
assert len(tt) == sum(1 for _p, j in sj('TypeTray') if j['type'] == 'a') == 28, len(tt)
arc = pairs('Arcade')
placed = {p['id'] for p in parts('Arcade') if model3d._is_placed(p)}
assert len(arc) >= 20, len(arc)
assert all(p['id'] in placed for ends in arc.values() for p, _j in ends), '没拼上的板不应该配对'

# 5) 弯板（活铰链）不配对；没拼起来的模型只有卡榫、没有配对；斜角的指接不转
assert not pairs('RoundedBox') and sj('RoundedBox'), 'RoundedBox：弯板的各段位置要按弯法算，不配对'
assert not model('Silverware').get('assembled') and sj('Silverware') and not pairs('Silverware')
reg = [j for p in parts('RegularBox') for j in p['joints'] if j['k'] in 'fF' and abs(j['angle']) != 90]
assert reg, 'RegularBox 应有斜角指接（用来检查不转换）'
assert len([1 for _p, j in sj('RegularBox') if j['type'] in ('a', 'b')]) == len([j for p in parts('RegularBox') for j in p['joints'] if j['k'] in 'fF']) - len(reg)

# 6) 能直接发给界面；每条都标了 gen（生成器画的齿）
for name in list(MODELS):
    json.dumps(model(name))
    assert all(j.get('gen') for _p, j in sj(name))

# 7) 不拖慢生成：板多的模型配对不超过 1 秒
big = parts('AgricolaInsert')
t0 = time.time()
model3d.sketch_joints(big, {**{k: v for k, v in model('AgricolaInsert').items() if k != 'parts'}})
assert time.time() - t0 < 1.0, time.time() - t0

print(f"PASS test_sketch_joints：ClosedBox 12 对、ABox 8 对（4 对插槽）、TypeTray 28 对、Arcade {len(arc)} 对；齿的角点都在轮廓上、插槽的齿在孔里；弯板 / 没拼起来的不配对、斜角指接不转")
