"""从 Boxes.py 学「哪条边配哪条边」：每个模型随机改几种尺寸，各拼一遍，多数尺寸一致的拼法记进 assembly_pairs.py。

为什么要换尺寸：默认尺寸常常长 = 宽 = 高（100 × 100 × 100），盖子和侧板互换也完全卡得上，光看这一个尺寸分不出哪种对；
换成长宽高各不相同的尺寸，碰巧相同的边就不存在了。同一个模型换尺寸，哪条边配哪条边不应该变。

用法（在仓库根目录）：
    .venv/bin/python scripts/assembly_lab/learn_pairs.py            # 重新学一遍，写 assembly_pairs.py（约 10 分钟）
    .venv/bin/python scripts/assembly_lab/learn_pairs.py --check    # 不写文件：用另外三种没参与学习的尺寸当答案，检查默认尺寸拼得对不对
"""
import collections
import contextlib
import io
import json
import os
import random
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
sys.path.insert(0, ROOT)
import assembler as A  # noqa: E402

OUT = os.path.join(ROOT, 'assembly_pairs.py')
SIZE = set('x y h hi w d l r z depth height width length radius diameter x1 y1 h1 h2 d1 d2 bottom_depth top_depth canheight candiameter '
           'canDiameter canHeight frontheight fronttop handleheight handlewidth deepz lidheight'.split())


def sizes(gen, seed):
    """只改尺寸、不改结构（格数不变），长宽高乘互不相同的系数。"""
    rng = random.Random(seed)
    out, fl = {}, []
    for g in gen['groups']:
        for p in g['params']:
            n, t, d = p['name'], p['type'], p['default']
            if t in ('float', 'int') and n in SIZE:
                try:
                    v = float(d)
                except (TypeError, ValueError):
                    continue
                if v > 15:
                    fl.append((n, v, t))
            elif n in ('sx', 'sy', 'sh') and isinstance(d, str):
                f, parts = rng.uniform(0.8, 1.45), []
                try:
                    for seg in d.split(':'):
                        for op in '*/':
                            if op in seg:
                                a, b = seg.split(op)
                                parts.append(f'{round(float(a) * f, 1)}{op}{b}')
                                break
                        else:
                            parts.append(str(round(float(seg) * f, 1)))
                    out[n] = ':'.join(parts)
                except ValueError:
                    pass
    fs = [0.83, 1.0, 1.17, 1.33, 1.52, 0.91, 1.09, 1.24, 1.43]
    rng.shuffle(fs)
    for i, (n, v, t) in enumerate(fl):
        q = v * fs[i % len(fs)] * rng.uniform(0.97, 1.03)
        out[n] = str(int(round(q)) if t == 'int' else round(q, 1))
    return out


def one(job):
    name, seed, *hinted = job
    import backend
    import model3d
    model3d._attach_by_joints = lambda parts, summary, *a: summary   # 这里只要板件，不要现有的装配
    api = backend.Api()
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            prm = {} if seed == 0 else sizes(api.get_generator(name), f'v{name}-{seed}')
            r = api.get_model(name, prm)
            if 'parts' not in r:
                return None
            parts = [p for p in r['parts'] if p.get('label') != '校准尺' and p.get('id') != 'reference']
            t0 = time.time()
            q = A.solve(parts, float(r['thickness']), hint=model3d._pair_table().get(name) if hinted else None)
        except (Exception, SystemExit) as exc:  # noqa: BLE001
            return {'name': name, 'seed': seed, 'error': repr(exc)[:200]}
    if q is None or not q['strips']:
        return None
    m = A.Model([A.Plate(p['outer'], p.get('holes'), float(r['thickness']), i) for i, p in enumerate(parts)])
    orb = [A.orbits(m, c) for c in range(len(m.rp))]
    lab = []
    for i in range(len(parts)):
        inv = {v: k for k, v in A.strip_rank(m, i).items()}
        lab.append([(m.cls[i], orb[m.cls[i]][inv[k]]) for k in range(len(inv))])
    return {'name': name, 'seed': seed, 'n': len(parts), 'ns': q['strips'], 'pairs': q['pairs'], 'lab': lab, 'placed': len(q['poses']), 'jointed': q['jointed'],
            'cost': q['cost'], 'explained': q['explained'], 'changed': bool(prm), 'dt': time.time() - t0}


def same(a, b, on):
    """a、b 两套配对放到结果 on 的那个尺寸下看，重合多少（一样的板、对称的边可以互换）。"""
    def key(pairs):
        L = on['lab']
        return collections.Counter(tuple(sorted((L[i][x], L[j][y]))) for (i, x), (j, y) in pairs if x < len(L[i]) and y < len(L[j]))
    x, y = key(a['pairs']), key(b['pairs'])
    u = sum((x | y).values())
    return sum((x & y).values()) / u if u else 1.0


def consensus(vs):
    """几种尺寸里最有代表性的结果，以及和它一致的比例。"""
    n = collections.Counter(r['n'] for r in vs).most_common(1)[0][0]
    vs = [r for r in vs if r['n'] == n]
    best = max(vs, key=lambda a: (sum(same(a, b, b) for b in vs), -a['cost'], -a['seed']))
    return best, sum(same(best, b, b) > 0.93 for b in vs) / len(vs)


def names():
    import backend
    return [e['name'] for g in backend.Api().list_groups() for e in g['generators']]


def solve_all(jobs):
    """两个进程一起算。用 ProcessPoolExecutor：哪个进程意外退出会直接报错，不会像 Pool 那样一直等下去。"""
    from concurrent.futures import ProcessPoolExecutor, as_completed
    out, t0 = collections.defaultdict(dict), time.time()
    with ProcessPoolExecutor(2) as ex:
        fs = {ex.submit(one, j): j for j in jobs}
        for k, f in enumerate(as_completed(fs), 1):
            r = f.result()
            if r and 'error' in r:
                print('出错', r['name'], r['seed'], r['error'], flush=True)
            elif r:
                out[r['name']][r['seed']] = r
            if k % 100 == 0:
                print(f'{k}/{len(jobs)}  {time.time() - t0:.0f} 秒', flush=True)
    return out


def learn(seeds=(1, 2, 3, 4, 5)):
    res = solve_all([(n, s) for n in names() for s in seeds])
    table = {}
    for n, d in sorted(res.items()):
        best, agree = consensus(list(d.values()))
        if best['placed'] >= 2 and agree >= 0.59 and best['explained'] >= 0.85:
            table[n] = {'n': best['n'], 'ns': best['ns'], 'pairs': sorted([[list(a), list(b)] for a, b in best['pairs']]),
                        'placed': best['placed'], 'cost': round(best['cost'], 2), 'agree': round(agree, 2), 'sizes': len(d)}
    return table, res


def check(table):
    """用没参与学习的三种尺寸当参考答案：它们拼法一致的模型，默认尺寸（带配对表 / 不带）拼得和它们一样吗。"""
    got = solve_all([(n, s) for n in names() for s in (0, 11, 12, 13)])
    hinted = solve_all([(n, 0, True) for n in names()])
    n = a = b = 0
    for name, d in sorted(got.items()):
        ref = [d[s] for s in (11, 12, 13) if s in d]
        if len(ref) < 3 or 0 not in d or name not in hinted:
            continue
        best, agree = consensus(ref)
        if agree < 0.99 or best['explained'] < 0.85 or len({r['n'] for r in ref + [d[0]]}) > 1:
            continue
        # 按默认尺寸的板比：默认尺寸常常是正方形，板转 90° 还是同一个样子，不算拼错
        x, y = same(best, d[0], d[0]) > 0.93, same(best, hinted[name][0], hinted[name][0]) > 0.93
        n, a, b = n + 1, a + x, b + y
        if not y:
            print('  和参考答案不一样：', name, '（配对表里有）' if name in table else '（配对表里没有）')
    print(f'有可靠参考答案的模型 {n} 个：默认尺寸直接拼对 {a} 个，带配对表拼对 {b} 个')


if __name__ == '__main__':
    t0 = time.time()
    if '--check' in sys.argv:
        from assembly_pairs import MODELS
        check(MODELS)
    else:
        table, res = learn()
        with open(OUT, 'w', encoding='utf-8') as f:
            f.write('"""Boxes 模型「哪条边配哪条边」的对照表。由 scripts/assembly_lab/learn_pairs.py 生成，不要手改。\n\n'
                    'n 板数；ns 每块板的卡带数；pairs 哪块板的第几条卡带配哪块板的第几条（编号见 assembler.strip_rank）；placed 能拼上几块；\n'
                    'cost 没接上的卡榫的代价；agree 几种随机尺寸里拼法一致的比例；sizes 试了几种尺寸。\n"""\n\nMODELS = {\n')
            for k, v in table.items():
                f.write(f'    {k!r}: ' + json.dumps(v, ensure_ascii=False, separators=(', ', ': ')) + ',\n')
            f.write('}\n')
        print(f'{len(res)} 个模型有能拼的板，{len(table)} 个学到了稳定的配对（其中 {sum(v["agree"] > 0.99 for v in table.values())} 个五种尺寸全一致），用时 {time.time() - t0:.0f} 秒')
