"""判卷：两件事分开判（出题机的题有标准答案）。

能咬合（fits）  ：零穿透 + 咬合点 + 连成一体。
拼对了（correct）：和标准答案是同一个东西——允许整体移动 / 转动 / 镜像，允许一模一样的板互换。

镜像为什么算对：板是平板挤出来的实体，整个结构照镜子以后，每块板就是原来那块翻个面，卡榫照样全对得上，
只看轮廓没有任何信息能区分（要靠刻字在哪一面）。镜像的情况单独记下来（mirror=True）。
"""
from __future__ import annotations

import numpy as np

def _pts(p):
    n = len(p.V)
    return np.concatenate([np.c_[p.V, np.zeros(n), np.ones(n)], np.c_[p.V, np.full(n, p.t), np.ones(n)]])


def same_solid(pa, Ma, pb, Mb, tol):
    """两块（同类的）板摆在世界里是不是同一个实体：顶点集合互相对得上。"""
    A = (Ma @ _pts(pa).T)[:3].T
    B = (Mb @ _pts(pb).T)[:3].T
    if np.abs(A.mean(0) - B.mean(0)).max() > tol:
        return False
    if len(A) > 240:                       # 点太多时抽样
        A = A[:: len(A) // 120]
    d = ((A[:, None] - B[None]) ** 2).sum(2)
    return bool(np.sqrt(d.min(1)).max() <= tol * 1.5)


def compare(model, got: dict, truth: list, tol=0.7):
    """got: {板下标: 4×4（这块板局部 → 世界）}。返回 {'right': 和答案一致的板数, 'total', 'mirror'}（取最好的对齐方式）。"""
    cls = model.cls
    n = len(truth)
    if not got:
        return {'right': 0, 'total': n, 'mirror': False, 'match': {}}
    size = [len(m) for m in model.members]
    piv = sorted(got, key=lambda i: (size[cls[i]], -model.nr[cls[i]]))[:4]
    best = (0, False, {})
    done = set()
    for r in piv:
        rep = model.reps[cls[r]]
        Gr = model.to_member[r]                       # 代表局部 → 这块局部
        for q in range(n):
            if cls[q] != cls[r]:
                continue
            Gq = model.to_member[q]
            for S in model.sym[cls[r]]:
                for mir in (False, True):
                    Z = np.eye(4)
                    if mir:
                        Z[2, 2] = -1
                        Z[2, 3] = model.rp[cls[r]].t
                    # g 把拼出来的第 r 块搬到答案里第 q 块的位置
                    g = truth[q] @ Gq @ S @ Z @ np.linalg.inv(got[r] @ Gr)
                    key = tuple(np.round(g[:3].ravel(), 1))
                    if key in done:
                        continue
                    done.add(key)
                    used, match = set(), {}
                    for i, Mi in got.items():
                        W = g @ Mi
                        c = W @ model.plates[i].cen
                        for j in range(n):
                            if j in used or cls[j] != cls[i]:
                                continue
                            cj = truth[j] @ model.plates[j].cen
                            if np.abs(c[:3] - cj[:3]).max() > tol:
                                continue
                            if same_solid(model.plates[i], W, model.plates[j], truth[j], tol):
                                used.add(j)
                                match[i] = j
                                break
                    if len(match) > best[0]:
                        best = (len(match), mir, match)
                    if best[0] == n:
                        return {'right': n, 'total': n, 'mirror': best[1], 'match': best[2]}
    return {'right': best[0], 'total': n, 'mirror': best[1], 'match': best[2]}


def member_poses(model, state):
    """搜索里的矩阵是「类代表局部 → 世界」，换成「这块板自己的局部 → 世界」。"""
    return {i: M @ np.linalg.inv(model.to_member[i]) for i, M in state.pose.items()}


def grade(model, groups: list[dict], truth, comp):
    """一道题可能有几个互不相连的结构：每一组拼出来的和每个结构比，一一对应，返回拼对的总块数。"""
    n = len(truth)
    cs = sorted(set(comp))
    tab = []
    for gi, g in enumerate(groups):
        for c in cs:
            idx = [i for i in range(n) if comp[i] == c]
            far = [truth[i] if comp[i] == c else _far(i) for i in range(n)]
            r = compare(model, g, far)
            # 只数落在这个结构里的
            tab.append((sum(1 for j in r['match'].values() if comp[j] == c), gi, c, len(idx), len(g), r['match']))
    tab.sort(key=lambda r: -r[0])
    ug, uc, right, whole = set(), set(), 0, True
    for k, gi, c, nc, ng, _m in tab:
        if gi in ug or c in uc:
            continue
        ug.add(gi); uc.add(c)
        right += k
        whole &= k == nc == ng
    whole &= len(uc) == len(cs) and len(groups) == len(cs)
    return {'right': right, 'total': n, 'all': whole}


def _far(i):
    M = np.eye(4)
    M[:3, 3] = (1e5 * (i + 1), 7e4 * (i + 3), 3e4)
    return M
