"""弯板考试：带活铰链的 Boxes 模型，随机改尺寸、圆角、分段数、边的样式，各拼一遍。

能咬合 = 全部板都装上、卡榫全接上、没有穿透；
拼对 = 另外用一套不看卡榫的标准核对：两块端板平行、对齐、隔开的距离等于弯板的内宽，弯板一共拐的角度等于应该拐的（圆角盒 360°、U 形盒 180°……），
      绕一整圈的首尾要接上。这几条都是从生成器的画法直接得出来的，和求解算法无关。

用法（在仓库根目录）：.venv/bin/python scripts/assembly_lab/bend_exam.py 0 40 [模型名...] [--bare]
（每个模型考这么多种参数；--bare：当成别的软件导入的图纸，只给轮廓和切缝，生成器的记录、板名都不给）
"""
import contextlib
import io
import math
import os
import random
import sys
import time

import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
sys.path.insert(0, ROOT)

# 每个模型：应该拐多少度（一共）、是不是绕一整圈、两块端板隔多远（哪个参数；True = 参数是外部尺寸，要减两个板厚）
MODELS = {
    'RoundedBox': (360, True, 'sh', True), 'RoundedRegularBox': (360, True, 'h', False), 'HeartBox': (360, True, 'h', False), 'FlexBox': (360, True, 'h', True),
    'DoubleFlexDoorBox': (360, True, 'y', True), 'FlexBox5': (360, True, 'h', True), 'UBox': (180, False, 'h', False), 'FlexBox2': (180, False, 'x', True),
    'FlexBox4': (180, False, 'h', True), 'FlexBox3': (90, False, 'z', True), 'Shoe': (None, False, 'width', False), 'FlexBook': (180, False, 'h', False),
}


def params(name, rng):
    """随机参数。太小、太挤的（圆角比边还大、两个圆角之间没有直段）也会出现，那也是用户会填的。"""
    u = lambda a, b: round(rng.uniform(a, b), 1)          # noqa: E731
    q = {'thickness': rng.choice([2.0, 2.5, 3.0, 3.0, 3.0, 4.0, 5.0]), 'burn': rng.choice([0.0, 0.05, 0.1, 0.1, 0.15])}
    t = q['thickness']
    if name == 'RoundedBox':
        q.update(x=u(60, 220), y=u(60, 180), sh=str(u(30, 140)), radius=u(8, 40), wallpieces=rng.choice([1, 1, 2, 3, 4]), edge_style=rng.choice('ffFh'), top=rng.choice(['hole', 'closed', 'lid']))
        q['radius'] = min(q['radius'], round((q['x'] - 2 * t) / 2 - 1, 1))       # 圆角直径比 x 还大时生成器画出来的图是坏的（上游只检查了 y）
    elif name == 'RoundedRegularBox':
        q.update(sides=rng.choice([3, 4, 5, 6, 7, 8]), h=u(30, 110), inner_size=u(90, 200), radius=u(6, 25), wallpieces=rng.choice([0, 0, 1, 2, 3]), top=rng.choice(['hole', 'lid', 'closed']))
    elif name == 'HeartBox':
        q.update(x=u(90, 220), h=u(25, 80), top=rng.choice(['closed', 'hole', 'lid']))
    elif name in ('FlexBox', 'DoubleFlexDoorBox', 'FlexBox2', 'FlexBox4', 'FlexBox5'):
        q.update(x=u(70, 180), y=u(70, 180), h=u(60, 160), latchsize=8)
        if name != 'FlexBox5':
            q.update(radius=u(8, 30))
    elif name == 'FlexBox3':
        q.update(x=u(70, 160), y=u(60, 150), z=u(60, 150), h=u(8, 25), radius=u(6, 25))
    elif name == 'UBox':
        q.update(x=u(60, 180), y=u(50, 150), h=u(40, 150), radius=u(10, 45))
    elif name == 'Shoe':
        h = u(70, 130)
        q.update(width=u(50, 90), length=u(150, 230), height=h, frontheight=u(25, h * 0.5), fronttop=u(15, 30), tophole=u(50, 90), radius=u(15, 40))
    elif name == 'FlexBook':
        q.update(x=u(60, 120), y=u(25, 50), h=u(90, 170))
    del t
    return {k: str(v) for k, v in q.items()}


def one(job):
    name, seed, *more = job
    bare = bool(more and more[0])
    import backend
    import model3d
    rng = random.Random(f'{name}-{seed}')
    prm = params(name, rng)
    api = backend.Api()
    t0 = time.time()
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            r = api.get_model(name, prm)
        except (Exception, SystemExit) as exc:  # noqa: BLE001
            return {'name': name, 'seed': seed, 'prm': prm, 'error': repr(exc)[:160]}
    if 'parts' not in r:
        return {'name': name, 'seed': seed, 'prm': prm, 'error': str(r.get('error'))[:160]}
    t = float(r['thickness'])
    ps = [p for p in r['parts'] if p.get('id') != 'reference' and p.get('label') != '校准尺']
    import assembler
    nflex = sum(assembler.is_flex(p) for p in ps)
    if not nflex:
        return {'name': name, 'seed': seed, 'prm': prm, 'error': '圆角太小，图纸里没有活铰链（上游画出来的本来就装不起来）'}
    if bare:
        t0 = time.time()
        ps = [{k: p[k] for k in ('id', 'name', 'outer', 'holes', 'lines', 'matrix', 'bbox')} for p in ps]
        q = model3d.free_assembly(ps, t)
        for p in ps:
            p['joined'] = p['id'] in q['poses']
            p['matrix'] = q['poses'].get(p['id'], p['matrix'])
            if p['id'] in q['bends']:
                p['bend'] = q['bends'][p['id']]
        r = {'assembled': bool(q['poses']), 'joint_open': q['open']}
    on = [p for p in ps if model3d._is_placed(p)]
    bent = [p for p in on if p.get('bend')]
    out = {'name': name, 'seed': seed, 'prm': prm, 'dt': time.time() - t0, 'n': len(ps), 'on': len(on), 'bent': len(bent), 'open': r.get('joint_open'), 'why': ''}
    rep = model3d.pose_report(ps, t, {}, [p['id'] for p in on]) if on else {}
    out['hit'] = any(v['collide'] for v in rep.values())
    out['bite'] = bool(r['assembled']) and len(bent) == nflex and not out['hit'] and (len(on) == len(ps) or name in ('FlexBook',) or (prm.get('top') == 'lid' and len(on) == len(ps) - 1)) and not r.get('joint_open')
    out['right'] = bool(bent) and len(bent) == nflex and not out['hit'] and check(name, ps, on, bent, t, prm, out)
    return out


def check(name, ps, on, bent, t, prm, out):
    """不看卡榫，只看弯好的样子对不对。"""
    import model3d
    turn, whole, key, outside = MODELS[name]
    ends, tot = [], 0.0
    axis = None
    for p in bent:
        b = model3d._bend_in(p['bend'])
        M = model3d._np_matrix(p['matrix'])
        ax = np.array([*b['axis'], 0.0])
        F = [M @ m for m in b['m']]
        d = [f[:3, :3] @ ax for f in F]
        w = F[0][:3, :3] @ np.array([-b['axis'][1], b['axis'][0], 0.0])
        axis = w if axis is None else axis
        if abs(abs(float(w @ axis)) - 1) > 1e-3:
            out['why'] = '几块弯板的折线不平行'
            return False
        a = 0.0
        for x, y in zip(d, d[1:]):
            a += math.degrees(math.atan2(float(np.cross(x, y) @ axis), float(x @ y)))
        tot += a
        c = [(f @ np.array([*(ax[:2] * s), t / 2, 1.0]))[:3] for f, s in zip(F, b['s'])]
        L = sum(float(np.linalg.norm(q - p_)) for p_, q in zip(c, c[1:]))
        ends.append((c[0], c[-1], L, b['s'][-1] - b['s'][0], a))
        if not 0.93 < L / (b['s'][-1] - b['s'][0]) < 1.17:
            out['why'] = f'弯板被拉长 / 压短太多 {L / (b["s"][-1] - b["s"][0]):.2f}'
            return False
    want = turn
    if name == 'HeartBox':
        want = None                                         # 两块各拐 180°，中间的尖角不归弯板管
        if any(abs(abs(e[4]) - 180) > 3 for e in ends):
            out['why'] = '心形的两边应该各拐 180°'
            return False
    if want is not None and abs(abs(tot) - want) > 3:
        out['why'] = f'一共拐了 {tot:.0f}°，应该是 {want}°'
        return False
    if whole:                                               # 首尾相接：每个头都要有另一个头挨着（沿折线方向错开不算）
        P = [e[k] - axis * float(e[k] @ axis) for e in ends for k in (0, 1)]
        for i, p in enumerate(P):
            if min(float(np.linalg.norm(p - q)) for j, q in enumerate(P) if j != i) > 2.6 * t + 1.0:
                out['why'] = f'弯板首尾没接上，差 {min(float(np.linalg.norm(p - q)) for j, q in enumerate(P) if j != i):.1f} mm'
                return False
    # 端板：法线和折线平行的那几块（最大的两块）要对齐
    lay = [p for p in on if not p.get('bend') and abs(float(model3d._np_matrix(p['matrix'])[:3, 2] @ axis)) > 0.999]
    lay.sort(key=lambda p: -abs(model3d._area(p['outer'])))
    if len(lay) < 2:
        out['why'] = '端板不到两块'
        return False
    box = []
    for p in lay[:2]:
        q = model3d._corners(p, model3d._np_matrix(p['matrix']), t)
        q = np.array([(model3d._np_matrix(p['matrix']) @ np.array([x, y, t / 2, 1.0]))[:3] for x, y in p['outer']])
        h = float((q @ axis).mean())
        q = q - np.outer(q @ axis, axis)
        box.append((h, (q.min(0) + q.max(0)) / 2, np.sort(np.ptp(q, 0))))
    if np.linalg.norm(box[0][1] - box[1][1]) > 0.35:
        out['why'] = f'两块端板没对齐，差 {np.linalg.norm(box[0][1] - box[1][1]):.1f} mm'
        return False
    g, need = abs(box[0][0] - box[1][0]) - t, float(prm[key]) - 2 * t * outside
    if abs(g - need) > 0.5:
        out['why'] = f'端板隔开 {g:.1f} mm，应该是 {need:.1f}'
        return False
    return True


if __name__ == '__main__':
    from concurrent.futures import ProcessPoolExecutor
    lo, hi = int(sys.argv[1]), int(sys.argv[2])
    bare = '--bare' in sys.argv
    names = [a for a in sys.argv[3:] if not a.startswith('--')] or list(MODELS)
    jobs = [(n, s, bare) for n in names for s in range(lo, hi)]
    with ProcessPoolExecutor(2) as ex:
        R = list(ex.map(one, jobs, chunksize=4))
    tot = bite = right = 0
    for n in names:
        rs = [r for r in R if r['name'] == n]
        ok = [r for r in rs if 'error' not in r]
        b, g = sum(r['bite'] for r in ok), sum(r['right'] for r in ok)
        tot, bite, right = tot + len(ok), bite + b, right + g
        print(f'{n}：{len(ok)} 题，能咬合 {b}，拼对 {g}' + (f'（另有 {len(rs) - len(ok)} 题生成不了）' if len(rs) > len(ok) else '') + f'，平均 {np.mean([r["dt"] for r in ok] or [0]):.1f} 秒，最慢 {max([r["dt"] for r in ok] or [0]):.1f} 秒')
        for r in rs:
            if 'error' in r:
                print('   生成不了', r['seed'], r['error'][:110])
            elif not (r['bite'] and r['right']):
                print('   ', r['seed'], f"装上 {r['on']}/{r['n']} 弯 {r['bent']} 没接 {r['open']} 穿透 {r['hit']} 拼对 {r['right']}", r['why'], {k: v for k, v in r['prm'].items() if k != 'burn'})
    print(f'合计 {tot} 题：能咬合 {bite}（{100 * bite / max(tot, 1):.1f}%），拼对 {right}（{100 * right / max(tot, 1):.1f}%）')
