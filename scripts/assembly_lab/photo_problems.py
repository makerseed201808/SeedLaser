"""给「照着实物图拼」出题：一套板 + 所有卡得上的拼法，随便挑一种当「实物」。照片由 photo_exam.mjs 画。

只留卡榫分不出来的题（至少两种拼法卡得一样全）：这才是真正要靠照片的。
用法（在仓库根目录）：
    .venv/bin/python scripts/assembly_lab/photo_problems.py 400000 400300 /tmp/photo.json
    node scripts/assembly_lab/photo_exam.mjs /tmp/photo.json
"""
import json
import os
import random
import sys
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, '..', '..'), HERE]
import assembler as A  # noqa: E402
import synth  # noqa: E402


def one(seed):
    q = synth.make(seed)
    if q is None or len(q['parts']) > 16:
        return None
    r = A.solve(q['parts'], q['t'], wide=10)
    if r is None or len(r['groups']) != 1 or len(r['poses']) != len(q['parts']):
        return None
    cost = [0.0, *r['alt_costs']]
    same = [k for k, c in enumerate(cost) if c < 0.6]
    if len(same) < 2:
        return None
    return {'seed': seed, 'kind': q['kind'], 't': q['t'], 'real': random.Random(seed).choice(same), 'plates': {str(i): {'outer': p['outer'], 'holes': p['holes']} for i, p in enumerate(q['parts'])},
            'cands': [{'pose': {str(i): [round(float(x), 4) for x in M.T.ravel()] for i, M in P.items()}, 'cost': c} for P, c in zip([r['poses'], *r['alts']], cost)]}


if __name__ == '__main__':
    lo, hi, out = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
    with Pool(2) as p:
        R = [r for r in p.imap(one, range(lo, hi), chunksize=2) if r]
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(R, f)
    print(f'{hi - lo} 个种子里有 {len(R)} 题卡榫分不出来（平均 {sum(len(r["cands"]) for r in R) / max(1, len(R)):.1f} 种拼法）')
