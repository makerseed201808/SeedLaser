"""D 线：通用自动装配（assembler.py）。运行：.venv/bin/python tests/py/test_assembler.py

「能咬合」和「拼对」是两回事，分开验：
  1. Boxes 生成器出的题（scripts/assembly_lab/boxes_exam.py：5 个有手写配方的模型，随机尺寸 / 板厚 / 边的样式），
     板的名字和边类型都去掉、顺序打乱，只看轮廓从零拼，和配方的位置逐块比；
  2. 出题机的题（scripts/assembly_lab/synth.py：盒子、格架、桌子、台阶、盒身 + 盒盖……随机翻面、转向、间隙），和标准答案逐块比；
  3. 切片插接题（半槽十字的曲面切片）：全部咬合；拼对率另外报；
  4. 已经摆好的板（配方）不动；同样的输入算两次结果一样；
  5. 没有卡榫的平面件拼不了要返回 None；带活铰链的板不参与；孔比板还宽的坏图纸不报错；
  6. 板厚设错了，能从图纸上找出真正的板厚；
  7. 光看轮廓分不出来的拼法（前板和后板互换也卡得上）要放进 alts，不能只给一个答案。
"""
import math
import os
import sys

import numpy as np

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')
sys.path[:0] = [ROOT, os.path.join(ROOT, 'scripts', 'assembly_lab')]
import assembler as A  # noqa: E402
import boxes_exam  # noqa: E402
import exam  # noqa: E402

pct = lambda rows, k: sum(bool(r[k]) for r in rows) / len(rows)  # noqa: E731

# 1) Boxes 生成器出的题
rows = [r for r in map(boxes_exam.one, range(1000, 1036)) if 'skip' not in r]
assert len(rows) >= 30, len(rows)
bx = pct(rows, 'ok'), pct(rows, 'altok')
bad = [(r['seed'], r['name'], r['prm']) for r in rows if not r['altok'] and r['prm'].get('top_edge') != 'c']      # c 是弹性卡扣盖，要掰弯了装，已知拼不上
assert bx[0] >= 0.88 and not bad, ('Boxes 题拼对率低了', bx, bad)

# 2) 出题机
rows = [r for r in (exam.one((s, None)) for s in range(1000, 1050)) if r]
assert pct(rows, 'fit') == 1.0, ('有题没能全部咬合', [r['seed'] for r in rows if not r['fit']])
sy = pct(rows, 'okb')
assert sy >= 0.9, ('出题机拼对率低了', sy, [r['seed'] for r in rows if not r['okb']])

# 3) 切片插接
rows = [r for r in (exam.one((s, None)) for s in range(201000, 201030)) if r]
assert pct(rows, 'fit') == 1.0, ('切片题有没咬合上的', [r['seed'] for r in rows if not r['fit']])
sl = pct(rows, 'okb')
assert sl >= 0.45, ('切片题拼对率低了', sl)


# 4) 摆好的板不动；结果可重复
def box(w, d, h, t, finger=10):
    """一个五面盒子的图纸（自己画的，不经过 Boxes）：底板四边出榫，四面墙互相指接。"""
    def teeth(L, out, first):
        """长 L 的边上，奇数段交替凸 / 凹：返回沿边的 (位置, 深度) 折线。out = 凸齿往外，first = 第一段是不是凸。"""
        n = max(3, int(L // finger) | 1)
        q = []
        for i in range(n):
            a, b, up = L * i / n, L * (i + 1) / n, (i % 2 == 0) == first
            q += [(a, out if up else 0.0), (b, out if up else 0.0)]
        return q

    def panel(a, b, edges):
        """a × b 的板，四条边（下、右、上、左）各是 None（平）或 (凸齿深, 第一段是不是凸)；坐标是板的外尺寸里去掉齿以后的矩形。"""
        pts = []
        for (ox, oy, dx, dy, L), e in zip(((0, 0, 1, 0, a), (a, 0, 0, 1, b), (a, b, -1, 0, a), (0, b, 0, -1, b)), edges):
            for s, o in (teeth(L, *e) if e else [(0, 0.0), (L, 0.0)]):
                pts.append([ox + dx * s + dy * o, oy + dy * s - dx * o])
        return {'outer': pts, 'holes': []}
    wi, di, hi = w - 2 * t, d - 2 * t, h - t
    f, g = (t, True), (t, False)
    return [panel(wi, di, [f, f, f, f]), panel(wi, hi, [g, f, None, f]), panel(wi, hi, [g, f, None, f]), panel(di, hi, [g, g, None, g]), panel(di, hi, [g, g, None, g])]


parts = box(120, 80, 50, 3)
q = A.solve(parts, 3.0)
assert q and len(q['poses']) == 5 and q['open'] == 0 and q['explained'] == 1.0, q and {k: v for k, v in q.items() if k != 'poses'}
q2 = A.solve(parts, 3.0)
assert all((q['poses'][i] == q2['poses'][i]).all() for i in range(5)), '同样的图纸算两次，结果应该一模一样'
seeds = {0: q['poses'][0], 1: q['poses'][1]}
T = np.eye(4)
T[:3, 3] = (7.0, -3.0, 11.0)
seeds = {i: T @ M for i, M in seeds.items()}
q3 = A.solve(parts, 3.0, seeds=seeds)
assert len(q3['poses']) == 5 and q3['open'] == 0 and all(np.abs(q3['poses'][i] - seeds[i]).max() < 1e-9 for i in seeds), '摆好的板不应该动，剩下的接上去'
z = [float((M @ np.array([0, 0, 1.5, 1.0]))[2]) for M in (q['poses'][0],)]
assert abs(abs(q['poses'][0][2, 2]) - 1) < 1e-9 and z[0] < 1, '底板应该平躺在最下面'

# 5) 拼不了的
flat = [{'outer': [[0, 0], [60, 0], [60, 40], [0, 40]], 'holes': []}, {'outer': [[100 + 20 * math.cos(a / 9), 20 * math.sin(a / 9)] for a in range(56)], 'holes': []}]
assert A.solve(flat, 3.0) is None
hinge = {'outer': [[0, 0], [100, 0], [100, 40], [0, 40]], 'holes': [], 'lines': [[[x, 2], [x, 38]] for x in range(20, 80, 2)]}
assert A.is_flex(hinge) and not A.is_flex(parts[0])
broken = [dict(parts[0]), {**parts[1], 'holes': [[[-20, 20], [200, 20], [200, 30], [-20, 30]]]}, *parts[2:]]                  # 一条缝把板切成两截
q = A.solve(broken, 3.0)
assert q is not None and len(q['poses']) >= 4, '坏掉的一块不应该影响其它板'

# 6) 板厚
pk = [t for t, _s in A.thickness_peaks(parts)]
assert any(abs(t - 3) < 0.05 for t in pk), pk
t, q = A.find_thickness(parts)
assert abs(t - 3) < 0.05 and len(q['poses']) == 5, (t, q and len(q['poses']))

# 7) 分不出来的要说：一排（单列）格子的托盘，前板和后板轮廓一样卡得上，只有前板的提手孔不同
r = boxes_exam.one(30)
assert not r['ok'] and r['altok'] and r['alts'] >= 1, r

# 8) 整套板都在手上时，只靠一条边挂着的板不算装好（strict）：盒子再多给一块前板，没有地方可去
more = parts + [parts[1]]
q = A.solve(more, 3.0)
q2 = A.solve(more, 3.0, strict=0.51)
assert len(q2['poses']) == 5 and q2['open'] == 0 and len(q2['groups']) == 1, (len(q2['poses']), q2['open'], q2['groups'])
assert len(q['poses']) >= len(q2['poses'])

# 9) 轮廓点很多、摆法也很多时分批算：结果和一次全算一样（一次全算要几个 GB 内存）
a = np.linspace(0, 2 * np.pi, 900, endpoint=False)
gear = np.c_[(60 + 4 * np.sign(np.sin(30 * a))) * np.cos(a), (60 + 4 * np.sign(np.sin(30 * a))) * np.sin(a)].tolist()
g, p0 = A.Plate(gear, [], 3.0, 0), A.Plate(parts[1]['outer'], parts[1]['holes'], 3.0, 1)
rng = np.random.default_rng(1)
Ms = np.repeat(np.eye(4)[None], 700, 0)
for k in range(len(Ms)):
    v = np.linalg.qr(rng.normal(size=(3, 3)))[0]
    Ms[k, :3, :3] = v * np.sign(np.linalg.det(v))
    Ms[k, :3, 3] = rng.uniform(-50, 50, 3)
one = A._pair_eval(g, np.eye(4), p0, Ms, 0.3, 0.45, True)
many = A.pair_eval_many(g, np.eye(4), p0, Ms)
assert all(np.allclose(x, y, equal_nan=True) for x, y in zip(one, many)), '分批算的结果应该和一次全算一样'

# 10) 图纸差零点几毫米照样能拼：榫头比缺口宽 0.5 mm
fat = [dict(p) for p in parts]
fat[0] = {**parts[0], 'outer': [[x * 1.002, y * 1.002] for x, y in parts[0]['outer']]}
q = A.solve(fat, 3.0)
assert q and len(q['poses']) == 5 and q['open'] == 0, q and (len(q['poses']), q['open'])

print(f'PASS test_assembler：Boxes 题拼对 {bx[0]:.0%}（算上「其它拼法」{bx[1]:.0%}），出题机全咬合 100%、拼对 {sy:.0%}，切片全咬合 100%、拼对 {sl:.0%}；'
      '摆好的板不动；结果可重复；没卡榫的返回 None；能从图纸找出板厚；分不出来的拼法会列出来')
