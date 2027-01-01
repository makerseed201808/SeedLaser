"""考试二：题目由 Boxes.py 自己的生成器出，标准答案是软件里手写的装配配方（model3d 的 5 个配方模型）。

每题随机选一个配方模型、随机尺寸 / 板厚 / 边的样式，把板件的名字、边类型都去掉，只留轮廓，让通用算法从零拼，再和配方的位置逐块比。

用法（在仓库根目录）：.venv/bin/python scripts/assembly_lab/boxes_exam.py 起始题号 结束题号 [-v]
"""
import collections
import contextlib
import io
import os
import random
import sys
import time
from multiprocessing import Pool

import numpy as np

sys.path[:0] = [os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'), os.path.dirname(os.path.abspath(__file__))]
import assembler as A  # noqa: E402
import judge  # noqa: E402


def params(rng):
    name = rng.choice(['ABox', 'ClosedBox', 'UniversalBox', 'BasedBox', 'TypeTray', 'TypeTray'])
    size = lambda a, b: str(round(rng.uniform(a, b), rng.choice([0, 0, 1])))  # noqa: E731
    p = {'thickness': rng.choice(['2', '3', '3', '4', '5', '6']), 'outside': rng.choice(['0', '1'])}
    if rng.random() < 0.3:
        p['FingerJoint_finger'] = p['FingerJoint_space'] = rng.choice(['1.5', '3.0', '4.0'])
    if name == 'TypeTray':
        p['sx'] = ':'.join(size(30, 90) for _ in range(rng.randint(1, 4)))
        p['sy'] = ':'.join(size(30, 90) for _ in range(rng.randint(1, 3)))
        p['h'] = size(30, 120)
        p['bottom_edge'] = rng.choice(['F', 'h', 's'])
        if rng.random() < 0.3:
            p['hi'] = str(round(float(p['h']) * rng.uniform(0.4, 0.9)))
        if rng.random() < 0.3:
            p['fingerholes'] = rng.choice(['inside-only', 'front'])
        # 前板的提手孔默认 70 × 30：板太小时会把板切断（图纸本身就是坏的），按板的大小改小，放不下就不要
        wide, high = sum(float(v) for v in p['sx'].split(':')) - 30, float(p['h']) / 2.2 - 6
        p['gw'], p['gh'] = (str(int(min(70, wide))), str(int(min(30, high)))) if wide > 20 and high > 10 and rng.random() < 0.6 else ('0', '30')
    else:
        p['x'], p['y'], p['h'] = size(45, 260), size(45, 260), size(30, 200)
        if name in ('ABox', 'UniversalBox'):
            p['bottom_edge'] = rng.choice(['F', 'h', 's'])
        if name == 'UniversalBox':
            p['top_edge'] = rng.choice(['e', 'e', 'c', 'E', 'S', 'G', 'y'])
            p['vertical_edges'] = rng.choice(['finger joints', 'finger holes'])
    return name, p


def one(seed):
    import backend
    import model3d
    model3d._attach_by_joints = lambda parts, summary, *a: summary   # 只要配方摆好的位置
    rng = random.Random(f'box{seed}')
    name, prm = params(rng)
    with contextlib.redirect_stdout(io.StringIO()):
        r = backend.Api().get_model(name, prm)
    if 'parts' not in r or not r.get('assembled'):
        return {'seed': seed, 'name': name, 'skip': str(r.get('error') or '没有配方')[:80], 'prm': prm}
    parts = [p for p in r['parts'] if p.get('label') != '校准尺' and p.get('id') != 'reference']
    if any(not (p.get('face') or str(p['id']).startswith('inner')) for p in parts):
        return {'seed': seed, 'name': name, 'skip': '配方没把板放全', 'prm': prm}
    t = float(r['thickness'])
    truth = [np.array(p['matrix'], float).reshape(4, 4).T for p in parts]
    if prm.get('top_edge') != 'c':                                  # 卡扣盖（c）本来就要掰弯了装，重叠是正常的，算题
        pl = [A.Plate(p['outer'], p.get('holes'), t, i) for i, p in enumerate(parts)]
        if max(float(A.pair_eval_many(pl[i], truth[i], pl[j], truth[j][None])[0][0]) for i in range(len(pl)) for j in range(i)) > 0.7:
            return {'seed': seed, 'name': name, 'skip': '参数不合理，图纸是坏的（孔把卡榫切断了、脚叠在一起）', 'prm': prm}
    bare = [{'outer': p['outer'], 'holes': p.get('holes')} for p in parts]
    order = list(range(len(parts)))
    rng.shuffle(order)                                              # 顺序也打乱，不让算法占便宜
    bare, truth = [bare[i] for i in order], [truth[i] for i in order]
    t0 = time.time()
    q = A.solve(bare, t)
    dt = time.time() - t0
    pl = [A.Plate(p['outer'], p['holes'], t, i) for i, p in enumerate(bare)]
    m = A.Model(pl)
    joints = lambda P: sum(int(A.pair_eval_many(pl[i], P[i], pl[j], P[j][None])[1][0]) for i in P for j in P if i < j)  # noqa: E731
    out = {'seed': seed, 'name': name, 'prm': prm, 'n': len(parts), 'dt': dt, 'ev': joints(dict(enumerate(truth)))}
    if q is None:
        return {**out, 'fit': False, 'right': 0, 'ok': False, 'got': 0, 'alts': 0, 'altok': False}
    c = judge.grade(m, [{i: q['poses'][i] for i in g} for g in q['groups']], truth, [0] * len(parts))
    altok = c['all'] or any(len(a) == len(parts) and judge.compare(m, a, truth)['right'] == len(parts) for a in q['alts'])
    return {**out, 'fit': len(q['poses']) == len(parts) and len(q['groups']) == 1 and q['open'] == 0, 'right': c['right'], 'ok': c['all'], 'got': joints(q['poses']) if len(q['groups']) == 1 else 0,
            'alts': len(q['alts']), 'altok': altok, 'open': q['open']}


if __name__ == '__main__':
    with Pool(2) as p:
        rows = list(p.imap(one, range(int(sys.argv[1]), int(sys.argv[2])), chunksize=2))
    skip = [r for r in rows if 'skip' in r]
    rows = [r for r in rows if 'skip' not in r]
    by = collections.defaultdict(lambda: [0, 0])
    for r in rows:
        by[r['name']][0] += 1
        by[r['name']][1] += r['ok']
        if '-v' in sys.argv and not r['ok']:
            print(f"  题{r['seed']} {r['name']} 板{r['n']} 对{r['right']} 咬合{r['got']}/答案{r['ev']} 没接上{r.get('open')} 其它拼法{r['alts']}（里面有对的：{r['altok']}） {r['prm']}")
    n = max(1, len(rows))
    print(f"{len(rows)} 题（另有 {len(skip)} 题配方没有答案，不算）：全咬合 {sum(r['fit'] for r in rows) / n:.1%}，拼对 {sum(r['ok'] for r in rows) / n:.1%}，"
          f"拼对或者对的那种在「其它拼法」里 {sum(r['altok'] for r in rows) / n:.1%}；平均 {sum(r['dt'] for r in rows) / n:.2f} 秒，最慢 {max(r['dt'] for r in rows):.1f} 秒")
    print('  各模型：' + '，'.join(f'{k} {v[1]}/{v[0]}' for k, v in sorted(by.items())))
    print('  不算的原因：', dict(collections.Counter(r['name'] + '：' + r['skip'] for r in skip)))
