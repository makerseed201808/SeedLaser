"""考试：出题机的题，分开报「全咬合」和「拼对」。

用法（在仓库根目录）：.venv/bin/python scripts/assembly_lab/exam.py 起始题号 结束题号 [-v]
题号 0 ~ 999 开发时看过，10000 ~ 10599 用来拟合权重；没看过的题从 500000 开始，只在最后考一次。
"""
import collections
import os
import sys
import time
from multiprocessing import Pool

sys.path[:0] = [os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'), os.path.dirname(os.path.abspath(__file__))]
import assembler as A  # noqa: E402
import judge  # noqa: E402
import synth  # noqa: E402


def one(a):
    sd, w = a
    q = synth.make(sd)
    if q is None:                                   # 这个随机结构不合理（板被切断），换下一题
        return None
    t = q['t']
    pls = [A.Plate(p['outer'], p['holes'], t, i, p['label']) for i, p in enumerate(q['parts'])]
    t0 = time.time()
    m = A.Model(pls)
    g, sr = A.assemble(m, w)
    dt = time.time() - t0
    got = [judge.member_poses(m, s) for s in g]
    c = judge.grade(m, got, q['truth'], q['comp'])
    bare = A.Model([A.Plate(p['outer'], p['holes'], t, i) for i, p in enumerate(q['bare'])])
    cb = judge.grade(bare, got, q['truth'], q['comp'])
    nc = len(set(q['comp']))
    ev = sum(int(A.pair_eval_many(pls[i], q['truth'][i], pls[j], q['truth'][j][None])[1][0]) for i in range(len(pls)) for j in range(i + 1, len(pls))
             if q['comp'][i] == q['comp'][j])
    return dict(seed=sd, kind=q['kind'], n=len(pls), fit=len(g) == nc and sum(len(s.pose) for s in g) == len(pls), right=c['right'], bare=cb['right'],
                ok=c['all'], okb=cb['all'], dt=dt, ev=ev, got=[int(s.ev) for s in g], sizes=[len(s.pose) for s in g], play=q['play'], kerf=q['kerf'], t=t)


def run(lo, hi, w=None, procs=2):
    with Pool(procs) as p:
        return [r for r in p.map(one, [(s, w) for s in range(lo, hi)], chunksize=4) if r]


def report(rows, verbose=False, title=''):
    n = max(1, len(rows))
    by = collections.defaultdict(lambda: [0, 0])
    for r in rows:
        by[r['kind']][0] += 1
        by[r['kind']][1] += r['okb']
        if verbose and not r['okb']:
            tie = '（两种拼法咬合一样多，光看轮廓分不出）' if sum(r['got']) >= r['ev'] else ''
            print(f"  题{r['seed']} {r['kind']} 板{r['n']} 对{r['bare']} 组{r['sizes']} 咬合{sum(r['got'])}/答案{r['ev']} 板厚{r['t']} 间隙{r['play']} 补偿{r['kerf']}{tie}")
    tie = sum(1 for r in rows if not r['okb'] and sum(r['got']) >= r['ev'])
    s = dict(n=len(rows), fit=sum(r['fit'] for r in rows) / n, right=sum(r['okb'] for r in rows) / n, strict=sum(r['ok'] for r in rows) / n,
             plates=sum(r['bare'] for r in rows) / max(1, sum(r['n'] for r in rows)), tie=tie, mean=sum(r['dt'] for r in rows) / n, worst=max([r['dt'] for r in rows], default=0))
    print(f"{title}{len(rows)} 题：全咬合 {s['fit']:.1%}，拼对 {s['right']:.1%}（错的里有 {tie} 题是两种拼法咬合一样多）；连装饰孔的正反也对 {s['strict']:.1%}；"
          f"位置对的板 {s['plates']:.1%}；平均 {s['mean']:.2f} 秒，最慢 {s['worst']:.1f} 秒")
    print('  各类：' + '，'.join(f'{k} {v[1]}/{v[0]}' for k, v in sorted(by.items())), flush=True)
    return s


if __name__ == '__main__':
    report(run(int(sys.argv[1]), int(sys.argv[2])), '-v' in sys.argv)
