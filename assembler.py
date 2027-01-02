"""通用自动装配：只看板子的轮廓和板厚，自己认卡榫、自己摸索怎么拼（D 线，2027-01-01）.

不依赖 Boxes.py 的内部信息，导入的图纸、自己画的板也能用。三步：

1. 认卡榫（strips）。「台阶边」= 长度约等于板厚、两边都拐直角的短边：榫头的侧边、凹口的侧边、插孔的短边、半槽的槽底都是它。
   同一条直线上的一串台阶组成一条「卡带」——另一块板就从这条带子穿过 / 顶住。
2. 找配合（relations）。两块板垂直相交处是一条线，沿这条线一块有料的地方另一块必须是空的；
   A 的料正好在 B 开始有料处结束 = 一个「咬合点」。指接、榫头插孔、半槽十字都是这同一件事，不分类型处理。
   不是直角的拼接（多边形盒）按齿深和多边形板的转角算。
3. 摸索（Search）。已装好的板上还没接上的卡带 = 空位。每一步：把能接到某个空位上的候选全部查出来，
   每个候选按一组特征打分 → 同一个空位的候选（加上「都不对」）合起来算概率 → 先接歧义最小的空位；
   有歧义时同时保留几种装法往下试（束搜索）；接完还有很多卡榫没接上，就换起点、放宽分叉再试；
   允许拼成几件（盒身 + 盒盖），最后比总概率。

打分的权重不是手写的：用出题机（scripts/assembly_lab）生成带标准答案的结构，按答案最大似然拟合出来的。
运行时只是一个加权公式，没有神经网络，不联网。工作量按计算次数封顶，不看时间，结果不随电脑快慢变。

「能咬合」不等于「拼对」：只看轮廓时，镜像、对称板的正反、尺寸碰巧相同的板互换，都同样咬合得上。
solve() 的结果里 explained（卡榫接上的比例）和 conf（每块板的把握）就是给界面区分这两件事用的。
"""
from __future__ import annotations

import math

import numpy as np

LEVELS = ((0.5, 0.5), (0.12, 0.12), (0.12, 0.88), (0.88, 0.12), (0.88, 0.88))


def ring_area(r):
    x, y = r[:, 0], r[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def clean_ring(pts, eps=0.008):
    """去掉重复点和共线的中间点。"""
    r = np.asarray(pts, float)
    if len(r) > 1 and np.hypot(*(r[0] - r[-1])) < eps:
        r = r[:-1]
    for _ in range(3):
        n = len(r)
        if n < 3:
            return r
        nxt = np.roll(r, -1, 0)
        r = r[np.hypot(*(nxt - r).T) > eps]
        n = len(r)
        if n < 3:
            return r
        a, c = np.roll(r, 1, 0), np.roll(r, -1, 0)
        d = c - a
        L = np.hypot(d[:, 0], d[:, 1])
        off = np.abs(d[:, 0] * (r[:, 1] - a[:, 1]) - d[:, 1] * (r[:, 0] - a[:, 0])) / np.maximum(L, 1e-9)
        along = ((r - a) * d).sum(1) / np.maximum(L, 1e-9)
        keep = (off > eps) | (along < -eps) | (along > L + eps) | (L < eps)
        if keep.all():
            break
        # 连续几个共线点不能同时按旧邻居判断后一起删：隔一个删一个
        drop = np.flatnonzero(~keep)
        sel = np.ones(n, bool)
        last = -5
        for i in drop:
            if i - last > 1 and not (i == n - 1 and not sel[0]):
                sel[i] = False
                last = i
        r = r[sel]
    return r


def _tidy(rings):
    """孔切到板边、孔和孔叠在一起（提手孔比板还宽、两个图形挨着开孔）时，按真正切下来的样子重新求轮廓；正常的板原样返回。"""
    import shapely
    from shapely.geometry import Polygon
    o = rings[0]
    lo, hi = o.min(0), o.max(0)
    bb = np.array([(*h.min(0), *h.max(0)) for h in rings[1:]])
    apart = ((bb[:, None, 0] > bb[None, :, 2]) | (bb[:, None, 2] < bb[None, :, 0]) | (bb[:, None, 1] > bb[None, :, 3]) | (bb[:, None, 3] < bb[None, :, 1]))
    inside = (bb[:, :2] > lo).all() and (bb[:, 2:] < hi).all()
    if inside and apart[~np.eye(len(bb), dtype=bool)].all() and len(bb) > 40:
        return rings                                          # 孔很多、互不挨着：不花时间细查
    try:
        if Polygon(o, rings[1:]).is_valid:
            return rings
        q = shapely.make_valid(Polygon(o)).difference(shapely.union_all([shapely.make_valid(Polygon(h)) for h in rings[1:]]))
        big = max((g for g in getattr(q, 'geoms', [q]) if g.geom_type == 'Polygon'), key=lambda g: g.area)
        out = [clean_ring(np.asarray(big.exterior.coords))] + [clean_ring(np.asarray(r.coords)) for r in big.interiors]
        out = [out[0]] + [r for r in out[1:] if len(r) >= 3 and abs(ring_area(r)) >= 0.05]
        return [out[0] if ring_area(out[0]) > 0 else out[0][::-1]] + [r if ring_area(r) < 0 else r[::-1] for r in out[1:]]
    except Exception:  # noqa: BLE001
        return rings                                          # 图形坏到求不出来：按原来的轮廓算


class Plate:
    """一块板：局部坐标 (x, y, z)，z ∈ [0, t]。"""

    def __init__(self, outer, holes, t, idx=-1, label=''):
        self.t = float(t)
        self.idx = idx
        self.label = label
        o = clean_ring(outer)
        if ring_area(o) < 0:
            o = o[::-1]
        rings = [o]
        for h in holes or []:
            h = clean_ring(h)
            if len(h) < 3:
                continue
            a = ring_area(h)
            if abs(a) < 0.05:
                continue
            rings.append(h if a < 0 else h[::-1])
        if len(rings) > 1:
            rings = _tidy(rings)
            o = rings[0]
        self.rings = rings
        self.V = np.concatenate(rings)
        nxt = []
        base = 0
        for r in rings:
            n = len(r)
            nxt.append(np.r_[base + 1:base + n, base])
            base += n
        self.nxt = np.concatenate(nxt)
        self.X, self.Y = self.V[:, 0], self.V[:, 1]
        self.Xn, self.Yn = self.X[self.nxt], self.Y[self.nxt]
        self.lo, self.hi = o.min(0), o.max(0)
        areas = [ring_area(r) for r in rings]
        self.area = float(sum(areas))
        self.gross = float(areas[0])
        cx = cy = 0.0
        for r in rings:
            x, y = r[:, 0], r[:, 1]
            xn, yn = np.roll(x, -1), np.roll(y, -1)
            c = x * yn - xn * y
            cx += float(((x + xn) * c).sum()) / 6
            cy += float(((y + yn) * c).sum()) / 6
        A = self.area if abs(self.area) > 1e-9 else 1.0
        self.cen = np.array([cx / A, cy / A, self.t / 2, 1.0])
        self.corners = np.array([[x, y, z, 1.0] for x in (self.lo[0], self.hi[0]) for y in (self.lo[1], self.hi[1])
                                 for z in (0.0, self.t)]).T
        self._poly = None
        self._slim = None

    @property
    def poly(self):
        if self._poly is None:
            from shapely.geometry import Polygon
            p = Polygon(self.rings[0], [r for r in self.rings[1:]])
            self._poly = p if p.is_valid else p.buffer(0)
        return self._poly

    @property
    def slim(self):
        """缩进 0.08 mm 的轮廓（平行板重叠检查用，避免贴边算成重叠）。"""
        if self._slim is None:
            self._slim = self.poly.buffer(-0.08)
        return self._slim

    def cuts(self, px, py, dx, dy, outer=False):
        """直线 (px,py)+s(dx,dy) 上有料的区间端点（排好序，偶数下标 = 开始，奇数下标 = 结束）。outer：只看外轮廓，中间的孔不管。"""
        h = dx * (self.Y - py) - dy * (self.X - px)
        hn = h[self.nxt]
        m = (h > 0) != (hn > 0)
        if outer:
            m[len(self.rings[0]):] = False
        if not m.any():
            return _EMPTY
        h0, h1 = h[m], hn[m]
        g0 = dx * (self.X[m] - px) + dy * (self.Y[m] - py)
        g1 = dx * (self.Xn[m] - px) + dy * (self.Yn[m] - py)
        s = g0 + h0 / (h0 - h1) * (g1 - g0)
        s.sort()
        return s

    def aabb(self, M):
        c = M[:3] @ self.corners
        return c.min(1), c.max(1)


_EMPTY = np.zeros(0)


def inv_rigid(M):
    R = M[:3, :3].T
    out = np.eye(4)
    out[:3, :3] = R
    out[:3, 3] = -R @ M[:3, 3]
    return out


def inv_rigid_many(M):
    R = np.swapaxes(M[:, :3, :3], 1, 2)
    out = np.zeros_like(M)
    out[:, 3, 3] = 1
    out[:, :3, :3] = R
    out[:, :3, 3] = -np.einsum('kij,kj->ki', R, M[:, :3, 3])
    return out


def parallel_overlap(A: Plate, MA, B: Plate, MB) -> float:
    """两块平行的板：厚度方向也重叠时，重叠面积的平方根（mm）；不重叠 = 0。"""
    R = inv_rigid(MA) @ MB
    z0 = R[2, 3]
    z1 = z0 + B.t * R[2, 2]
    lo, hi = max(0.0, min(z0, z1)), min(A.t, max(z0, z1))
    if hi - lo <= 0.04 * min(A.t, B.t) + 0.02:
        return 0.0
    c = R[:3] @ B.corners
    if (c[:2].min(1) > A.hi - 0.1).any() or (c[:2].max(1) < A.lo + 0.1).any():
        return 0.0
    from shapely import affinity
    q = affinity.affine_transform(B.slim, [R[0, 0], R[0, 1], R[1, 0], R[1, 1], R[0, 3], R[1, 3]])
    a = A.slim.intersection(q).area
    return math.sqrt(a) if a > 0.05 else 0.0


def boxes_apart(a, b, gap=0.05):
    return (a[0] > b[1] + gap).any() or (b[0] > a[1] + gap).any()


# ------------------------------------------------------------------ 一批摆法一起算

_LV = np.array(LEVELS)


def _cuts_many(pl: Plate, px, py, dx, dy):
    """L 条直线和板的交点：补齐成 (L, n) 的数组（空位填 inf），每行从小到大，偶数列开始、奇数列结束。"""
    X, Y = pl.X, pl.Y
    rx, ry = X[None, :] - px[:, None], Y[None, :] - py[:, None]
    h = dx[:, None] * ry - dy[:, None] * rx
    pos = h > 0
    m = pos != pos[:, pl.nxt]
    li, vi = np.nonzero(m)
    L = len(px)
    if len(li) == 0:
        return np.full((L, 2), np.inf)
    vj = pl.nxt[vi]
    h0, h1 = h[li, vi], h[li, vj]
    g0 = dx[li] * rx[li, vi] + dy[li] * ry[li, vi]
    g1 = dx[li] * rx[li, vj] + dy[li] * ry[li, vj]
    s = g0 + h0 / (h0 - h1) * (g1 - g0)
    o = np.lexsort((s, li))
    li, s = li[o], s[o]
    cnt = np.bincount(li, minlength=L)
    st = np.cumsum(cnt) - cnt
    out = np.full((L, int(cnt.max())), np.inf)
    out[li, np.arange(len(li)) - st[li]] = s
    return out


def pair_eval_many(A: Plate, MA, B: Plate, MBs, tol=0.3, slack=0.45, flat=True):
    """B 的 K 种摆法对 A：返回 (穿透量 (K,), 咬合点 (K,), 没对上 (K,), 交线在 A 里 (px,py,dx,dy), 交线在 B 里 (...))。

    轮廓点很多、摆法也很多时分批算：一次全算要几个 GB 内存（OrganPipe 上千个点的板，几千种摆法）。
    flat=False：两块板平行时不查重叠（当作没穿透），用来先粗筛一遍。"""
    step = max(8, 120000 // (len(A.X) + len(B.X)))
    if len(MBs) <= step:
        return _pair_eval(A, MA, B, MBs, tol, slack, flat)
    got = [_pair_eval(A, MA, B, MBs[k:k + step], tol, slack, flat) for k in range(0, len(MBs), step)]
    return tuple(np.concatenate(v) for v in zip(*got))


def _pair_eval(A: Plate, MA, B: Plate, MBs, tol, slack, flat):
    K = len(MBs)
    pen, cnt, mis = np.zeros(K), np.zeros(K, int), np.zeros(K, int)
    la, lb = np.zeros((K, 4)), np.zeros((K, 4))
    R = inv_rigid(MA) @ MBs
    n = R[:, :3, 2]
    par = np.abs(n[:, 2]) > 0.99995
    for k in np.flatnonzero(par):
        pen[k] = parallel_overlap(A, MA, B, MBs[k]) if flat else 0.0
        la[k, 2] = lb[k, 2] = np.nan
    ix = np.flatnonzero(~par)
    if len(ix) == 0:
        return pen, cnt, mis, la, lb
    R, n = R[ix], n[ix]
    k = len(ix)
    sn2 = n[:, 0] ** 2 + n[:, 1] ** 2
    sn = np.sqrt(sn2)
    lx, ly = -n[:, 1] / sn, n[:, 0] / sn
    oB = R[:, :3, 3]
    za, zb = _LV[:, 0] * A.t, _LV[:, 1] * B.t                            # (5,)
    kk = (n * oB).sum(1)[:, None] + zb[None] - n[:, 2:3] * za[None]      # (k,5)
    px, py = n[:, 0:1] * kk / sn2[:, None], n[:, 1:2] * kk / sn2[:, None]
    v = np.stack([px - oB[:, 0:1], py - oB[:, 1:2], za[None] - oB[:, 2:3]], 2)      # (k,5,3)
    qx = (v * R[:, None, :3, 0]).sum(2)
    qy = (v * R[:, None, :3, 1]).sum(2)
    ex = R[:, 0, 0] * lx + R[:, 1, 0] * ly
    ey = R[:, 0, 1] * lx + R[:, 1, 1] * ly
    rep = lambda a: np.repeat(a, 5)
    a = _cuts_many(A, px.ravel(), py.ravel(), rep(lx), rep(ly))
    b = _cuts_many(B, qx.ravel(), qy.ravel(), rep(ex), rep(ey))
    a0, a1, b0, b1 = a[:, 0::2], a[:, 1::2], b[:, 0::2], b[:, 1::2]
    with np.errstate(invalid='ignore'):
        d = np.minimum(a1[:, :, None], b1[:, None, :]) - np.maximum(a0[:, :, None], b0[:, None, :])
        d = np.where(d > slack, d, 0.0)
        d[~np.isfinite(d)] = 0.0
        ov = d.sum((1, 2)).reshape(k, 5).max(1)
        # 咬合点：只看板厚中间那条线
        A0, A1, B0, B1 = a0[0::5], a1[0::5], b0[0::5], b1[0::5]
        m1 = np.abs(A1[:, :, None] - B0[:, None, :]) <= tol             # A 结束 ↔ B 开始
        m2 = np.abs(A0[:, :, None] - B1[:, None, :]) <= tol             # A 开始 ↔ B 结束
        am1, am0 = m1.any(2), m2.any(2)
        bm0, bm1 = m1.any(1), m2.any(1)
        c = am1.sum(1) + am0.sum(1)
        fin = lambda q: np.where(np.isfinite(q), q, -np.inf).max(1)
        alo, ahi, blo, bhi = A0[:, 0], fin(A1), B0[:, 0], fin(B1)
        ins = lambda q, lo, hi: (q > lo[:, None] + tol) & (q < hi[:, None] - tol)
        x = ((ins(A0, blo, bhi) & ~am0).sum(1) + (ins(A1, blo, bhi) & ~am1).sum(1)
             + (ins(B0, alo, ahi) & ~bm0).sum(1) + (ins(B1, alo, ahi) & ~bm1).sum(1))
    pen[ix], cnt[ix], mis[ix] = ov, c, x
    la[ix] = np.c_[px[:, 0], py[:, 0], lx, ly]
    lb[ix] = np.c_[qx[:, 0], qy[:, 0], ex, ey]
    return pen, cnt, mis, la, lb

# ------------------------------------------------------------------ 认卡榫

class Strip:
    __slots__ = ('o', 'u', 'd', 's', 'pol', 'cells', 'iv', 'kind', 'n', 'ends', 'edge', 'partner', 'out', 'src', 'dep', 'rch')

    def __init__(self, o, u, d, s, pol, kind=''):
        self.o, self.u, self.d = o, u, d          # 中线上一点、方向（单位向量）、带宽
        self.s, self.pol = s, pol                 # 台阶位置（沿 u）、极性（+1 = 从这里开始有料）
        self.kind = kind
        self.n = len(s)
        self.cells = []                           # (中心, 宽, 有料?)
        for i in range(len(s) - 1):
            if pol[i] > 0 > pol[i + 1]:
                self.cells.append(((s[i] + s[i + 1]) / 2, s[i + 1] - s[i], True))
            elif pol[i] < 0 < pol[i + 1]:
                self.cells.append(((s[i] + s[i + 1]) / 2, s[i + 1] - s[i], False))
        self.iv = None
        self.ends = (float(s[0]), float(s[-1]))
        self.edge = False
        self.partner = True
        self.out = None
        self.dep = self.rch = -1.0                # 半槽：槽底到槽口的深度；槽底往里到对面板边的料长


def _sharpen(r, t):
    """把小圆角 / 小倒角 / 狗骨孔这类「两条长边之间的一串短边」还原成尖角，只用于认卡榫。"""
    n = len(r)
    if n < 6:
        return r
    d = np.roll(r, -1, 0) - r
    L = np.hypot(d[:, 0], d[:, 1])
    short = L < 0.34 * t
    if not short.any() or short.all():
        return r
    start = int(np.flatnonzero(~short)[0])
    order = [(start + i) % n for i in range(n)]
    out = []
    i = 0
    while i < n:
        e = order[i]
        if not short[e]:
            out.append(r[e])
            i += 1
            continue
        j = i
        tot = 0.0
        while j < n and short[order[j]]:
            tot += L[order[j]]
            j += 1
        e0 = order[i - 1]
        e1 = order[j % n]
        a, da = r[e0], d[e0]
        b, db = r[e1], d[e1]
        den = da[0] * db[1] - da[1] * db[0]
        ok = False
        if tot < 1.6 * t and abs(den) > 0.3 * L[e0] * L[e1]:
            s = ((b[0] - a[0]) * db[1] - (b[1] - a[1]) * db[0]) / den
            p = a + s * da
            if np.hypot(*(p - r[e])) < 0.9 * t and np.hypot(*(p - b)) < 0.9 * t and s > 0:
                out.append(p)
                ok = True
        if ok:
            # 这一串短边和下一条长边的起点合成一个尖角：下一条长边从 p 开始
            i = j
            if i < n:
                i += 1            # 下一条长边的起点已经由 p 代替
                # 起点 = p，长边本身保留（终点是它后面的点）
        else:
            for k in range(i, j):
                out.append(r[order[k]])
            i = j
    q = np.array(out)
    return q if len(q) >= 3 else r


def risers(pl: Plate, t_other: float, lo=0.40, hi=1.16, slack=0.3, ang=math.radians(7)):
    """台阶边列表：(中点, 卡带方向, 极性, 长度, 邻边长度 min)。长度 ∈ [lo·t - slack, hi·t + slack]。"""
    out = []
    sa = math.sin(ang)
    for ri, ring in enumerate(pl.rings):
        r = _sharpen(ring, pl.t)
        n = len(r)
        if n < 4:
            continue
        nx = np.roll(r, -1, 0)
        d = nx - r
        L = np.hypot(d[:, 0], d[:, 1])
        L = np.maximum(L, 1e-9)
        e = d / L[:, None]
        pe, ne = np.roll(e, 1, 0), np.roll(e, -1, 0)
        pL, nL = np.roll(L, 1), np.roll(L, -1)
        perp = (np.abs((pe * e).sum(1)) < sa) & (np.abs((ne * e).sum(1)) < sa)
        sel = perp & (L > max(lo * t_other, 0.8)) & (L < hi * t_other + slack)
        for i in np.flatnonzero(sel):
            m = (r[i] + nx[i]) / 2
            nrm = np.array([-e[i, 1], e[i, 0]])       # 左手边 = 有料
            u = nrm.copy()
            if u[0] < -1e-6 or (abs(u[0]) <= 1e-6 and u[1] < 0):
                u = -u
            pol = 1 if float(u @ nrm) > 0 else -1
            # 两条邻边往同一侧走（槽底 / 榫头顶）还是往两侧走（台阶）
            side_p = -float(pe[i] @ nrm)              # 上一条边从哪一侧过来
            side_n = float(ne[i] @ nrm)
            shape = 'U' if side_p * side_n > 0 else 'Z'
            nb = float(min(pL[i], nL[i]))
            # 外轮廓上又短又浅的「U」是榫头的顶边 / 缺口的底边（榫头宽度正好约等于板厚时），不是卡带上的台阶
            if ri == 0 and shape == 'U' and nb < 1.3 * t_other:
                continue
            out.append((m, u, pol, float(L[i]), nb, shape, side_n > 0, ri))
    return out


def strips(pl: Plate, t_other: float, off_tol=0.18, ang_tol=0.006, **kw):
    """把共线的台阶边归成卡带。"""
    rs = risers(pl, t_other, **kw)
    out = []
    used = [False] * len(rs)
    for i, (m, u, pol, L, nb, sh, into, ri) in enumerate(rs):
        if used[i]:
            continue
        grp = [i]
        c0 = u[0] * m[1] - u[1] * m[0]
        for j in range(i + 1, len(rs)):
            if used[j]:
                continue
            m2, u2 = rs[j][0], rs[j][1]
            if abs(u[0] * u2[1] - u[1] * u2[0]) > ang_tol:
                continue
            c = u[0] * m2[1] - u[1] * m2[0]
            if abs(c - c0) < off_tol and abs(rs[j][3] - L) < max(0.25, 0.12 * t_other):
                grp.append(j)
        for j in grp:
            used[j] = True
        ss = sorted((float(u @ rs[j][0]), rs[j][2], rs[j][5], rs[j][4], rs[j][6]) for j in grp)
        # 同一位置重复的去掉
        s, p, shp, nbs, intos = [], [], [], [], []
        for q in ss:
            if s and abs(q[0] - s[-1]) < 0.05 and q[1] == p[-1]:
                continue
            s.append(q[0]); p.append(q[1]); shp.append(q[2]); nbs.append(q[3]); intos.append(q[4])
        o = m - u * float(u @ m)
        st = Strip(o, u, L, np.array(s), np.array(p), 'U' if len(s) == 1 and shp[0] == 'U' else '')
        if len(s) == 1:
            # 单个台阶：只有半槽的槽底（邻边往没料的一侧走、够深）才有用
            if shp[0] != 'U' or nbs[0] < 0.8 * t_other:
                continue
            # 槽底：料在槽底之外，邻边从槽底往没料那侧走 → into（邻边在有料一侧）为 False
            st.kind = 'slot' if not intos[0] else 'peg'
            if st.kind == 'slot':
                _slot_ends(pl, st)
        set_ends(pl, st)
        st.src = {rs[j][7] for j in grp}
        out.append(st)
    # 方孔（边长约等于板厚）横竖都像卡带：留下能和别的孔连成一排的那个方向
    best = {}
    for st in out:
        for q in st.src:
            if q:
                best[q] = max(best.get(q, 0), st.n)
    return [st for st in out if not (st.n == 2 and len(st.src) == 1 and best.get(next(iter(st.src)), 0) >= 4)]


def _slot_ends(pl: Plate, st: Strip):
    """半槽的槽深和对面的料长。两块板十字插接时，一块的槽深应该等于另一块的料长：两头都齐平，说明真的是这两条槽相配。"""
    u, s0, p = st.u, float(st.s[0]), float(st.pol[0])
    nrm = np.array([-u[1], u[0]])
    iv = pl.cuts(st.o[0], st.o[1], u[0], u[1], outer=True)
    k = np.flatnonzero(np.abs((iv[0::2] if p > 0 else iv[1::2]) - s0) < 0.3)
    if len(k):
        st.rch = float(iv[1::2][k[0]] - s0 if p > 0 else s0 - iv[0::2][k[0]])
    d = []
    for sg in (1.0, -1.0):                                     # 槽口的位置：槽两边的板边取平均（板边可能是斜的、弯的）
        q = st.o + nrm * sg * (st.d / 2 + 0.4)
        iv = pl.cuts(q[0], q[1], u[0], u[1], outer=True)
        k = np.flatnonzero((iv[0::2] < s0 - p * 0.6) & (iv[1::2] > s0 - p * 0.6))
        if len(k):
            d.append(float(s0 - iv[0::2][k[0]] if p > 0 else iv[1::2][k[0]] - s0))
    if d:
        st.dep = sum(d) / len(d)


def set_ends(pl: Plate, st: Strip):
    """卡带所在的那条边从哪里到哪里：把贴着带子两条边线、和台阶连成一串的直边都算上。"""
    u = st.u
    nrm = np.array([-u[1], u[0]])
    V, W = pl.V - st.o, pl.V[pl.nxt] - st.o
    a, b = V @ nrm, W @ nrm
    h = st.d / 2
    on = (np.abs(a - b) < 0.06) & (np.abs(np.abs(a) - h) < 0.22)
    if not on.any():
        return
    p, q = V[on] @ u, W[on] @ u
    lo, hi = np.minimum(p, q), np.maximum(p, q)
    s0, s1 = float(st.s[0]), float(st.s[-1])
    # 从两头的台阶往外接：端点正好在台阶上的那一段直边
    for _ in range(3):
        m = (hi > s1 + 0.3) & (lo < s1 + 0.3)
        if not m.any():
            break
        s1 = float(hi[m].max())
    for _ in range(3):
        m = (lo < s0 - 0.3) & (hi > s0 - 0.3)
        if not m.any():
            break
        s0 = float(lo[m].min())
    st.ends = (s0, s1)
    st.edge = s1 - float(st.s[-1]) > 0.3 or float(st.s[0]) - s0 > 0.3
    if st.edge and st.n >= 2:
        # 带子两侧各往外探一点：料多的一侧是板内
        q = []
        for sg in (1.0, -1.0):
            p = st.o + nrm * sg * (h + 0.35 * pl.t)
            iv = pl.cuts(p[0], p[1], u[0], u[1])
            lo_, hi_ = np.maximum(iv[0::2], s0), np.minimum(iv[1::2], s1)
            q.append(float(np.maximum(hi_ - lo_, 0).sum()) if len(iv) else 0.0)
        L = max(s1 - s0, 1e-6)
        if max(q) > 0.6 * L and min(q) < 0.25 * L:
            st.out = -nrm if q[0] > q[1] else nrm


def strip_intervals(pl: Plate, st: Strip, t_other: float):
    """卡带上 3 条平行线（中线、两侧）上有料的区间。"""
    if st.iv is None:
        nrm = np.array([-st.u[1], st.u[0]])
        st.iv = []
        for f in (0.0, -0.38, 0.38):
            p = st.o + nrm * f * t_other
            st.iv.append(pl.cuts(p[0], p[1], st.u[0], st.u[1]))
    return st.iv


def _map_iv(iv, eps, c):
    return iv + c if eps > 0 else (c - iv)[::-1]


def _pad(iv):
    return iv[0::2], iv[1::2]


def _shift_eval(x, Y0, Y1, slack=0.45):
    """一条线上 A 的区间 x 对 B 的 K 种平移后的区间 (Y0, Y1)：(重叠总长 (K,))。"""
    x0, x1 = x[0::2], x[1::2]
    if len(x0) == 0 or Y0.shape[1] == 0:
        return np.zeros(len(Y0))
    d = np.minimum(x1[None, :, None], Y1[:, None, :]) - np.maximum(x0[None, :, None], Y0[:, None, :])
    return np.where(d > slack, d, 0.0).sum((1, 2))


def relations(A: Plate, sa: list[Strip], B: Plate, sb: list[Strip], tol=0.3, wtol=0.65, frac=0.5, max_rel=400, turns=()):
    """A、B 两块板（局部坐标）之间所有说得通的配合：[(咬合点数, B 局部 → A 局部 的 4×4, 覆盖率, A 的卡带号, B 的卡带号)]。

    配合 = A 的一条卡带 ↔ B 的一条卡带。沿带方向正 / 反（eps）× B 在 A 板面的哪一侧（side）。
    先用格子（榫头 / 缺口）的中心对出可能的平移量，再一批一起算咬合和重叠。
    """
    out = []
    cellsB = []
    for b in sb:
        y = np.array([c[0] for c in b.cells])
        v = np.array([c[1] for c in b.cells])
        fb = np.array([c[2] for c in b.cells], bool)
        cellsB.append((y, v, fb))
    for ia_, a in enumerate(sa):
        x = np.array([c[0] for c in a.cells])
        w = np.array([c[1] for c in a.cells])
        fa = np.array([c[2] for c in a.cells], bool)
        for ib_, b in enumerate(sb):
            multi = a.n >= 2 and b.n >= 2
            ra, rb = a.d / B.t, b.d / A.t
            right = 0.86 - 0.3 / B.t < ra and 0.86 - 0.3 / A.t < rb
            phis = [90.0] if right else []
            if multi and a.out is not None and b.out is not None and abs(a.d - b.d) < 0.12 + 0.02 * A.t and abs(A.t - B.t) < 0.05:
                r = (a.d + b.d) / (2 * A.t)
                if r < 0.975:
                    phis.append(_snap(math.degrees(math.asin(r)), turns))   # Boxes 的画法：齿深 = 板厚 × sin(转角)
                elif turns:
                    phis += [p for p in turns if p > 93]           # 尖角：齿深就是板厚，角度从多边形板上读
            if not phis:
                continue
            if multi:
                y, v, fb = cellsB[ib_]
                if len(x) == 0 or len(y) == 0:
                    continue
                dw = np.where(fa[:, None], w[:, None] - v[None], v[None] - w[:, None])    # 有料的格子比没料的宽多少
                ok = (fa[:, None] != fb[None]) & (np.abs(dw) <= wtol) & (dw <= 0.62)
                if not ok.any():
                    continue
                ii, jj = np.nonzero(ok)
            elif not (a.n == 1 and b.n == 1 and a.kind == 'slot' and b.kind == 'slot'):
                continue
            need = frac * min(a.n, b.n)
            ivA = ivB = None
            found = []
            for eps in (1, -1):
                if multi:
                    c = x[ii] - eps * y[jj]                       # s_a = eps · s_b + c
                    c = np.sort(c)
                    # 相邻差不到 0.3 的归一组
                    cut = np.flatnonzero(np.diff(c) > 0.12) + 1
                    st = np.r_[0, cut]
                    cnt = np.diff(np.r_[st, len(c)])
                    cs = np.add.reduceat(c, st) / cnt
                    cs = cs[2 * cnt + 1 >= need]
                    if len(cs) == 0:
                        continue
                else:
                    if a.pol[0] * b.pol[0] * eps >= 0:
                        continue
                    c0 = float(a.s[0] - eps * b.s[0])                # 两个槽底对齐
                    if min(a.dep, a.rch, b.dep, b.rch) > 0:
                        # 图纸带切缝补偿时，槽底对齐会让两块板错开一点，接得多了越差越多：槽口两头都齐平时按齐平来定位
                        g = float(a.pol[0]) * np.array([a.rch - b.dep, b.rch - a.dep])
                        if np.abs(g).max() < 0.8:
                            c0 += float(g.mean())
                    cs = np.array([c0])
                if ivA is None:
                    ivA, ivB = strip_intervals(A, a, B.t), strip_intervals(B, b, A.t)
                lines = []
                for iv in ivB:
                    q = iv if eps > 0 else -iv[::-1]
                    lines.append((cs[:, None] + q[None, 0::2], cs[:, None] + q[None, 1::2]))
                xs, xe = ivA[0][0::2], ivA[0][1::2]
                Y0, Y1 = lines[0]
                if len(xs) == 0 or Y0.shape[1] == 0:
                    continue
                m = ((np.abs(xe[None, :, None] - Y0[:, None, :]) <= tol).any(2).sum(1)
                     + (np.abs(xs[None, :, None] - Y1[:, None, :]) <= tol).any(2).sum(1))
                cov = m / max(1, min(a.n, b.n))
                good = (m >= 2) & (cov >= frac) if multi else m >= 1
                if not good.any():
                    continue
                good &= _shift_eval(ivA[0], Y0, Y1) <= 0.35
                for p in range(3):
                    for r in range(3):
                        if (p or r) and good.any():
                            g = np.flatnonzero(good)
                            good[g] &= _shift_eval(ivA[p], lines[r][0][g], lines[r][1][g]) <= 0.35
                found += [(int(m[k]), float(cov[k]), eps, float(cs[k])) for k in np.flatnonzero(good)]
            if not found:
                continue
            # 仿真统计：真配合 99.5% 就是这对边所有平移里咬合最多的那个，其余也不低于最好的 80%
            top = 0.79 * max(r[0] for r in found)
            for eps in (1, -1):
                g = [r for r in found if r[2] == eps and r[0] >= top]
                if not g:
                    continue
                c = np.array([r[3] for r in g])
                for phi, side in [(p, s) for p in phis for s in (1, -1)]:
                    M0 = _pose(A, a, B, b, eps, 0.0, side) if phi == 90.0 else _pose_angle(A, a, B, b, eps, 0.0, side, phi)
                    Ms = np.repeat(M0[None], len(g), 0)
                    Ms[:, 0, 3] += a.u[0] * c
                    Ms[:, 1, 3] += a.u[1] * c
                    k = len(g)
                    out.append((Ms, np.array([r[0] for r in g]), np.array([r[1] for r in g]), np.full(k, ia_), np.full(k, ib_), np.full(k, phi != 90.0)))
    if not out:
        return np.zeros((0, 4, 4)), np.zeros(0), np.zeros(0), np.zeros(0, int), np.zeros(0, int), np.zeros(0, bool)
    T, m, cov, ia, ib, an = (np.concatenate(z) for z in zip(*out))
    o = np.argsort(-m, kind='stable')[:max_rel]
    return T[o], m[o].astype(float), cov[o], ia[o], ib[o], an[o]


def _pose(A, a, B, b, eps, c, side):
    """B 局部 → A 局部：b 的中线落在 a 的中线上（都取板厚中间），B 的板面垂直于 A。"""
    # B 的基：u_b（沿带）、n_b（带的法向，板面内）、z_b
    ub = np.array([b.u[0], b.u[1], 0.0])
    nb = np.array([-b.u[1], b.u[0], 0.0])
    zb = np.array([0.0, 0.0, 1.0])
    ua = np.array([a.u[0], a.u[1], 0.0])
    za = np.array([0.0, 0.0, 1.0])
    U = eps * ua
    N = side * za                                   # n_b → ± z_a
    Z = np.array([U[1] * N[2], -U[0] * N[2], 0.0])  # z_b = u_b × n_b
    R = np.outer(U, ub) + np.outer(N, nb) + np.outer(Z, zb)
    pb = np.array([b.o[0], b.o[1], B.t / 2])        # b 中线上 s_b = 0 的点
    pa = np.array([a.o[0] + a.u[0] * c, a.o[1] + a.u[1] * c, A.t / 2])
    M = np.eye(4)
    M[:3, :3] = R
    M[:3, 3] = pa - R @ pb
    return M


def _snap(phi, turns):
    """从齿深反推的角度有零点几度误差，绕一圈会合不上：优先用多边形板上量到的角度，其次用正多边形的角度。"""
    c = [p for p in turns if abs(p - phi) < 3.5]
    if c:
        return min(c, key=lambda p: abs(p - phi))
    c = [p for p in (15.0, 20.0, 22.5, 24.0, 30.0, 36.0, 40.0, 45.0, 360 / 7, 60.0, 72.0) if abs(p - phi) < 1.6]
    return min(c, key=lambda p: abs(p - phi)) if c else phi


def _pose_angle(A, a, B, b, eps, c, side, phi):
    """非直角的板边拼接。phi = 转角（两块板外法线的夹角，六棱柱的侧壁是 60°）；内夹角 = 180° − phi。

    几何（Boxes.py edges.FingerJointBase.fingerLength 的约定）：两块板的内表面交于一条线 O；
    转角 ≤ 90° 时齿尖在 O 外 t·tan(phi/2)、齿根在 O 内 cos(phi)·t·tan(phi/2)；转角 > 90° 时齿根就在 O、齿尖在 O 外 t。
    """
    t = A.t
    th = math.radians(180 - phi)
    f = math.radians(phi)
    xc = t * math.tan(f / 2) * (1 - math.cos(f)) / 2 if phi <= 90 else t / 2
    z = np.array([0.0, 0.0, 1.0])
    ua, ea = np.array([a.u[0], a.u[1], 0.0]), np.array([a.out[0], a.out[1], 0.0])
    ub, eb = np.array([b.u[0], b.u[1], 0.0]), np.array([b.out[0], b.out[1], 0.0])
    ma = side * z                                             # A 的内表面朝哪
    body = math.cos(th) * -ea + math.sin(th) * ma              # B 的板身往哪走
    mb = math.sin(th) * -ea - math.cos(th) * ma                # B 的内表面朝哪
    W = np.stack([eps * ua, -body, mb], 1)
    dl = float(np.cross(ub, eb) @ z)
    sg = 1.0 if (np.linalg.det(W) > 0) == (dl > 0) else -1.0
    Lb = np.stack([ub, eb, sg * z], 1)
    R = W @ Lb.T
    oa = np.array([a.o[0], a.o[1], 0.0]) + c * ua - xc * ea + (t if side > 0 else 0.0) * z
    ob = np.array([b.o[0], b.o[1], 0.0]) - xc * eb + (t if sg > 0 else 0.0) * z
    M = np.eye(4)
    M[:3, :3] = R
    M[:3, 3] = oa - R @ ob
    return M


def turns_of(pl: Plate, sts) -> list[float]:
    """多边形板相邻两条带卡榫的边的转角（不是 90° 的）。"""
    n = [s.out for s in sts if s.out is not None]
    if len(n) < 2:
        return []
    an = sorted(math.degrees(math.atan2(v[1], v[0])) % 360 for v in n)
    out = []
    for i in range(len(an)):
        d = (an[(i + 1) % len(an)] - an[i]) % 360
        if 12 < d < 168 and abs(d - 90) > 2:
            out.append(d)
    return out


# ------------------------------------------------------------------ 相同的板

def _sig(p: Plate):
    return (len(p.V), round(p.area, 0), tuple(sorted(len(r) for r in p.rings)))


def _alignments(a: Plate, b: Plate, tol=0.06, first=False):
    """a 局部 → b 局部 的全部重合方式（4×4；包含翻面）。"""
    if _sig(a)[0] != _sig(b)[0] or abs(a.area - b.area) > 0.5 + 0.001 * a.area:
        return []
    va, vb = a.V - a.cen[:2], b.V - b.cen[:2]
    ra, rb = np.hypot(*va.T), np.hypot(*vb.T)
    if np.abs(np.sort(ra) - np.sort(rb)).max() > tol:
        return []
    i = int(np.argmax(ra))
    out = []
    ang_b = np.arctan2(vb[:, 1], vb[:, 0])
    for flip in (False, True):
        wa = va * np.array([1.0, -1.0]) if flip else va
        t0 = math.atan2(wa[i, 1], wa[i, 0])
        for j in np.flatnonzero(np.abs(rb - ra[i]) < tol):
            th = ang_b[j] - t0
            c, s = math.cos(th), math.sin(th)
            w = np.stack([c * wa[:, 0] - s * wa[:, 1], s * wa[:, 0] + c * wa[:, 1]], 1)
            # 每个点都要能在 b 里找到
            d2 = ((w[:, None, :] - vb[None, :, :]) ** 2).sum(2)
            if d2.min(1).max() > tol * tol * 4 or d2.min(0).max() > tol * tol * 4:
                continue
            M = np.eye(4)
            if flip:                                   # (x, y, z) → (x, -y, t - z)：实物翻个面
                M[:3, :3] = np.array([[c, s, 0], [s, -c, 0], [0, 0, -1.0]])
                z0 = a.t
            else:
                M[:3, :3] = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1.0]])
                z0 = 0.0
            ca = np.array([a.cen[0], a.cen[1], 0.0])
            M[:3, 3] = np.array([b.cen[0], b.cen[1], z0]) - M[:3, :3] @ ca
            if not any(np.abs(M - q).max() < 0.05 for q in out):
                out.append(M)
                if first:
                    return out
            if len(out) >= 16:
                return out
    return out




# 打分的权重（scripts/assembly_lab/train.py 用出题机的 860 道题拟合，2027-01-01）。每一项是什么见 Search.feats
WEIGHTS = {
    'bias': -4.5196,
    'm': 0.0720,
    'sqrt_m': 0.4023,
    'ns': 0.5713,
    'ns2': 0.5715,
    'miss': -0.1961,
    'cov_self': 3.2696,
    'cov_min': 2.8257,
    'full': 0.9430,
    'flush_in': 0.4630,
    'flush_n': -0.7000,
    'grow': 0.9750,
    'inside': 0.3917,
    'single': 0.2750,
    'slot': -0.0147,
    'touch': -0.5125,
    'open_self': 0.0494,
    'end_eq': 1.1041,
    'end_t': 0.6461,
    'end_bad': -0.7453,
    'slot_eq': 0.8280,
    'slot_bad': -0.0606,
    'slot_err': -1.1707,
    'align': 2.3431,
    'par': -3.0652,
    'overlap': 4.2108,
}
FEATS = list(WEIGHTS)
_W = np.array([WEIGHTS[k] for k in FEATS])

PARAMS = dict(
    beam=12, branch=6,            # 同时保留几种装法；一个空位最多分几个叉
    slots=4, per_slot=48,         # 每一步精确检查几个空位；每个空位最多查几个候选
    sure=0.97,                    # 把握到这个程度就不用再看别的空位了
    pen_max=0.7,                  # 取样线上的重叠超过这么多 mm 算穿透（真图纸常有零点几毫米的误差：SmallPartsTray2 差 0.62）
    min_cov=0.58,                 # 配合的覆盖率下限（仿真里真配合没有低于 0.6 的）
    p_cut=0.015, temp=1.0,        # 分叉时舍掉概率太小的；temp 越大越不舍得扔
    lose_big=3.0, lose_small=0.8, lose_one=2.2,    # 没接上的卡榫的代价：4 个台阶以上 / 2～3 个 / 半槽
    split=0.5, alts=3,            # 拼成几件时每块剩下的板的代价；第一件试几种
    good=3.0, rounds=3,           # 代价低于 good 就满意，不再加轮
    face=1.5,                     # 图纸那一面统一朝外（或统一朝里）的拼法加分：一套图纸一般都从同一侧画
    budget=0.0,                   # 工作量上限（按计算次数，不看时间）；0 = 按板数定
)
ROUNDS = (                        # 摸索的几轮：先快后细
    dict(beam=5, branch=5, temp=1.0, roots=1),
    dict(beam=10, branch=8, temp=1.0, roots=3),
    dict(beam=36, branch=16, temp=3.0, roots=1, slots=6, per_slot=80),
)


def _middle(p: Plate):
    """外轮廓的重心（不管中间的孔）。"""
    x, y = p.rings[0][:, 0], p.rings[0][:, 1]
    xn, yn = np.roll(x, -1), np.roll(y, -1)
    c = x * yn - xn * y
    k = 3 * float(c.sum())
    return np.array([float(((x + xn) * c).sum()) / k, float(((y + yn) * c).sum()) / k, p.t / 2, 1.0])


class Model:
    """一套板件：一样的板归成一类（可以翻面），认卡榫，算两两之间说得通的配合。"""

    def __init__(self, plates: list[Plate], params=None):
        self.P = dict(PARAMS, **(params or {}))
        self.P['pen_max'] = min(self.P['pen_max'], 0.24 * min(p.t for p in plates))      # 薄板（1 mm 卡纸、亚克力）容不下 0.7 mm 的误差
        self.plates = plates
        self.cls: list[int] = []
        self.to_member: list[np.ndarray] = []           # 类代表局部 → 这块板局部
        self.reps: list[int] = []
        for i, p in enumerate(plates):
            hit = None
            for c, r in enumerate(self.reps):
                g = _alignments(plates[r], p, first=True)
                if g:
                    hit = (c, g[0])
                    break
            if hit is None:
                self.reps.append(i)
                self.cls.append(len(self.reps) - 1)
                self.to_member.append(np.eye(4))
            else:
                self.cls.append(hit[0])
                self.to_member.append(hit[1])
        self.rp = [plates[r] for r in self.reps]
        self.sym = [(_alignments(p, p) if len(p.V) <= 400 else None) or [np.eye(4)] for p in self.rp]
        self.free = {}
        self.st = [strips(p, p.t) for p in self.rp]
        self.nr = [sum(s.n for s in st if s.n >= 2 or s.kind == 'slot') for st in self.st]
        self.members = [[i for i, c in enumerate(self.cls) if c == k] for k in range(len(self.reps))]
        self._r3, self._ras = {}, {}
        self.allow = None            # 只允许这些卡带配对：{(类a, 卡带, 类b, 卡带)}；None = 不限
        tn = []
        for p, st in zip(self.rp, self.st):
            for a in turns_of(p, st):
                if not any(abs(a - b) < 0.6 for b in tn):
                    tn.append(a)
        self.turns = tn[:6]
        self.cen = np.array([p.cen for p in self.rp])
        self.mid = np.array([_middle(p) for p in self.rp])
        self.SO = [np.array([s.o for s in st]).reshape(-1, 2) for st in self.st]
        self.SU = [np.array([s.u for s in st]).reshape(-1, 2) for st in self.st]
        self.SN = [np.array([s.n for s in st], int) for st in self.st]
        self.SE = [np.array([s.ends for s in st]).reshape(-1, 2) for st in self.st]
        self.SG = [np.array([s.edge for s in st], bool) for st in self.st]
        self.SK = [np.array([s.kind == 'slot' for s in st], bool) for st in self.st]
        self.SDR = [np.array([(s.dep, s.rch) for s in st]).reshape(-1, 2) for st in self.st]
        # 卡带的定位点和方向：半槽取槽底、朝有料的方向；其它取中点
        self.SP = [np.array([s.o + s.u * (s.s[0] if s.kind == 'slot' else (s.s[0] + s.s[-1]) / 2) for s in st]).reshape(-1, 2) for st in self.st]
        self.SV = [np.array([s.u * (s.pol[0] if s.kind == 'slot' else 1) for s in st]).reshape(-1, 2) for st in self.st]
        self.SL = [np.array([s.s[-1] - s.s[0] for s in st]) for st in self.st]
        self.SW = [np.array([s.n >= 2 or s.kind == 'slot' for s in st], bool) for st in self.st]

    def keys(self, Ms, c):
        """一批摆法的指纹（向量化）：返回 (旋转指纹 bytes 列表, 重心坐标 (k,3))。"""
        cen = Ms @ self.rp[c].cen
        S = np.stack([s[:3, :3] for s in self.sym[c]])           # (ns,3,3)
        Q = np.einsum('kij,sjl->ksil', Ms[:, :3, :3], S).reshape(len(Ms), len(S), 9)
        Q = np.round(Q * 25 + 0.13).astype(np.int8)
        if len(S) == 1:
            best = Q[:, 0]
        else:
            # 字典序最大的那个
            w = (Q.astype(np.int64) + 64)
            code = np.zeros(w.shape[:2], dtype=np.float64)
            for j in range(9):
                code = code * 129 + w[:, :, j]
            # 9 位 129 进制超出 float64 的精确范围，只在并列时才有影响：用前 7 位选，再按后 2 位补
            hi = np.zeros(w.shape[:2], dtype=np.int64)
            for j in range(8):
                hi = hi * 129 + w[:, :, j]
            lo = w[:, :, 8]
            m = hi.max(1, keepdims=True)
            lo2 = np.where(hi == m, lo, -1)
            idx = lo2.argmax(1)
            best = Q[np.arange(len(Ms)), idx]
        return [b.tobytes() for b in best], cen[:, :3]

    def rel3(self, a, b):
        """类 b → 类 a 的配合：(T, 咬合点, a 的卡带号, b 的卡带号)，按咬合点从多到少；b 自身对称造成的重复去掉。"""
        r = self._r3.get((a, b))
        if r is not None:
            return r
        lo, hi = (a, b) if a <= b else (b, a)
        if lo == hi and len(self.members[lo]) < 2:
            z = (np.zeros((0, 4, 4)), np.zeros(0), np.zeros(0, int), np.zeros(0, int), np.zeros(0, bool))
            self._r3[(lo, hi)] = z
            return z
        T, m, _cov, i, j, an = relations(self.rp[lo], self.st[lo], self.rp[hi], self.st[hi], max_rel=10 ** 6, frac=self.P['min_cov'], turns=self.turns)
        if self.allow is not None and len(T):
            k = np.array([(lo, int(x), hi, int(y)) in self.allow or (hi, int(y), lo, int(x)) in self.allow for x, y in zip(i, j)], bool)
            T, m, i, j, an = T[k], m[k], i[k], j[k], an[k]
        self._r3[(lo, hi)] = self._pk(T, m, i, j, an, hi)
        if lo != hi:
            # 反方向要用没去重的清单：去重只对「被摆的那块」自己的对称有效
            self._r3[(hi, lo)] = self._pk(inv_rigid_many(T), m, j, i, an, lo)
        return self._r3[(a, b)]

    def raster(self, c):
        """类 c 的粗略点阵：(左下角, 格子边长, 点阵, 板内的取样点)。"""
        r = self._ras.get(c)
        if r is None:
            import shapely
            p = self.rp[c]
            w = p.hi - p.lo
            e = float(w.max()) / 56
            nx, ny = int(math.ceil(w[0] / e)), int(math.ceil(w[1] / e))
            gx, gy = np.meshgrid(p.lo[0] + (np.arange(nx) + 0.5) * e, p.lo[1] + (np.arange(ny) + 0.5) * e)
            g = shapely.contains_xy(p.poly, gx, gy)
            k = max(1, int(math.sqrt(g.sum() / 240)))
            sub = np.zeros_like(g)
            sub[::k, ::k] = True
            pts = np.stack([gx[g & sub], gy[g & sub]], 1)
            self._ras[c] = r = (p.lo, e, g, pts if len(pts) else np.array([p.cen[:2]]))
        return r

    def overlap(self, a, Ma, b, Mbs):
        """类 b 的 K 种摆法和平行的类 a 那块板，投影到同一个面上重合多少（交 / 并）。"""
        lo, e, g, _p = self.raster(a)
        pts = self.raster(b)[3]
        R = inv_rigid(Ma) @ Mbs
        q = np.einsum('kij,pj->kpi', R[:, :2, :2], pts) + R[:, None, :2, 3]
        ix = np.floor((q - lo) / e).astype(int)
        ok = (ix[..., 0] >= 0) & (ix[..., 1] >= 0) & (ix[..., 0] < g.shape[1]) & (ix[..., 1] < g.shape[0])
        hit = np.zeros(ok.shape, bool)
        hit[ok] = g[ix[..., 1][ok], ix[..., 0][ok]]
        sa, sb = self.rp[a].area, self.rp[b].area
        i = np.minimum(hit.mean(1) * sb, sa)
        return i / (sa + sb - i)

    def find_partners(self):
        """每条卡带在整套板里有没有能配的对象。没有的多半是装饰槽或者误认的，不当成「没接上」。"""
        for st in self.st:
            for x in st:
                x.partner = False
        n = len(self.rp)
        for a in range(n):
            if not self.st[a]:
                continue
            for b in range(n):
                if not self.st[b]:
                    continue
                for k in set(self.rel3(a, b)[2].tolist()):
                    self.st[a][k].partner = True
        self.SA = [w & np.array([x.partner for x in st], bool) for w, st in zip(self.SW, self.st)]      # 真正有用的卡带

    def _pk(self, T, m, i, j, an, b):
        """去掉被摆的那块自身对称造成的重复（咬合点多的留下）。"""
        if len(T) == 0:
            return T, m, i, j, an
        rk, cen = self.keys(T, b)
        q = np.round(cen * 1.6 + 0.21).astype(int).tolist()
        seen, keep = set(), []
        for k, (r, c) in enumerate(zip(rk, q)):
            h = (r, c[0], c[1], c[2])
            if h not in seen:
                seen.add(h)
                keep.append(k)
        return T[keep], m[keep], i[keep], j[keep], an[keep]

    def strips_at(self, c, L, tol=0.4):
        """(K,4) 条线 (px,py,dx,dy) 各是类 c 的哪条卡带（没有 = -1）。"""
        o, u = self.SO[c], self.SU[c]
        if len(o) == 0 or len(L) == 0:
            return np.full(len(L), -1)
        par = np.abs(L[:, 2:3] * u[None, :, 1] - L[:, 3:4] * u[None, :, 0]) < 0.01
        off = np.abs(u[None, :, 0] * (L[:, 1:2] - o[None, :, 1]) - u[None, :, 1] * (L[:, 0:1] - o[None, :, 0]))
        m = par & (off < np.asarray(tol).reshape(-1, 1))
        return np.where(m.any(1), np.where(m, off, 9e9).argmin(1), -1)


# ------------------------------------------------------------------ 摸索

class State:
    __slots__ = ('pose', 'order', 'left', 'cand', 'lp', 'ev', 'links', 'boxes', 'conf', 'planes', 'lo', 'hi', 'got', 'fin', 'idx', 'code', 'todo', 'cost')

    def copy(self):
        s = State()
        s.pose = dict(self.pose)
        s.order = list(self.order)
        s.left = {k: list(v) for k, v in self.left.items()}
        s.cand = {k: dict(v) for k, v in self.cand.items()}
        s.lp, s.ev = self.lp, self.ev
        s.links = list(self.links)
        s.boxes = dict(self.boxes)
        s.conf = dict(self.conf)
        s.planes = [set(a) for a in self.planes]
        s.lo, s.hi = self.lo.copy(), self.hi.copy()
        s.got = dict(self.got)
        s.idx = dict(self.idx)
        s.code = list(self.code)
        s.todo = self.todo
        return s


def _q(v):
    return round(v * 4)


DEAD = 'x'


class Search:
    def __init__(self, model: Model, weights=None):
        self.m = model
        self.P = model.P
        self.w = _W if weights is None else weights
        self.work = 0.0
        self.cap = self.P['budget'] or min(300000.0, 150000.0 + 5000.0 * len(model.plates))
        self.lim = self.cap                            # 这一件最多做到哪儿：每件最多用掉剩下的四分之三，后面的件才有得算
        self.total = 0.0
        self.merge = 0.45 if not model.turns else max(0.45, 0.28 * model.rp[0].t)
        model.find_partners()

    # ------------------------------------------------------------ 状态

    def start(self, root, pool):
        m = self.m
        s = State()
        s.pose, s.order, s.links, s.boxes, s.conf, s.got = {}, [], [], {}, {}, {}
        s.left = {}
        for i in pool:
            s.left.setdefault(m.cls[i], []).append(i)
        s.cand, s.idx, s.code = {}, {}, []
        self._sym_root(m.cls[root])
        s.lp = s.ev = 0.0
        s.planes = [set(), set(), set()]
        s.lo, s.hi = np.full(3, np.inf), np.full(3, -np.inf)
        c = m.cls[root]
        s.left[c].remove(root)
        s.conf[root] = 1.0
        s.todo = None
        self._place(s, root, c, np.eye(4), [])
        return s

    def start_with(self, fixed, pool):
        """从已经摆好的几块板（{板号: 类坐标系 → 世界}，位置不动）开始，接着装剩下的。"""
        m = self.m
        s = State()
        s.pose, s.order, s.links, s.boxes, s.conf, s.got = {}, [], [], {}, {}, {}
        s.left = {}
        for i in pool:
            s.left.setdefault(m.cls[i], []).append(i)
        s.cand, s.idx, s.code = {}, {}, []
        self.G, self.nS, self.tr = np.eye(4)[None], 1, 0.0      # 位置已经定死，没有镜像 / 转向的等价摆法
        s.lp = s.ev = 0.0
        s.planes = [set(), set(), set()]
        s.lo, s.hi = np.full(3, np.inf), np.full(3, -np.inf)
        s.todo = None
        for i, M in fixed.items():
            c = m.cls[i]
            s.left[c].remove(i)
            s.conf[i] = 1.0
            who = []
            for j in s.order:
                if not boxes_apart(m.rp[c].aabb(M), s.boxes[j]):
                    _p, n, _x, la, lb = pair_eval_many(m.rp[m.cls[j]], s.pose[j], m.rp[c], M[None])
                    if n[0] > 0:
                        who.append((j, int(n[0]), int(m.strips_at(m.cls[j], la)[0]), int(m.strips_at(c, lb)[0])))
            self._place(s, i, c, M, who)
            self.expand(s)
        return s

    def _place(self, s, i, c, M, who):
        """把板 i（类 c）装到 M；who = [(已装好的板, 咬合点, 对方卡带, 自己卡带)]。然后把它带来的新候选加进表里。"""
        m = self.m
        bx = m.rp[c].aabb(M)
        for a in range(3):
            s.planes[a].add(_q(bx[0][a]))
            s.planes[a].add(_q(bx[1][a]))
        s.lo, s.hi = np.minimum(s.lo, bx[0]), np.maximum(s.hi, bx[1])
        s.pose[i] = M
        s.boxes[i] = bx
        s.order.append(i)
        s.code.append(self._code(c, M))
        for j, n, sa, sb in who:
            s.links.append((i, j, n))
            if sa >= 0:
                s.got[(j, sa)] = s.got.get((j, sa), 0) + n
            if sb >= 0:
                s.got[(i, sb)] = s.got.get((i, sb), 0) + n
        for k in range(len(m.st[c])):
            s.got.setdefault((i, k), 0)
        s.todo = (i, c)

    def expand(self, s):
        """刚装上的那块板带来的新候选（只从还空着的卡带出发）。"""
        if s.todo is None:
            return
        m = self.m
        i, c = s.todo
        s.todo = None
        M = s.pose[i]
        isopen = np.array([self.is_open(s, i, c, k) for k in range(len(m.st[c]))], bool)
        if not isopen.any():
            return
        for q, left in s.left.items():
            if not left:
                continue
            T, ev, sa, sb, an = m.rel3(c, q)
            if not len(T):
                continue
            sel = isopen[sa]
            if not sel.any():
                continue
            T, ev, sa, sb, an = T[sel], ev[sel], sa[sel], sb[sel], an[sel]
            mt = self.merge
            W = np.einsum('ij,kjl->kil', M, T)
            self.work += len(W)
            rk, cen = m.keys(W, q)
            tab = s.cand.setdefault(q, {})
            base = np.floor(cen).astype(int)
            fr = cen - base
            near = ((fr < 0.3) | (fr > 0.7))
            for k in range(len(W)):
                b = tuple(base[k])
                hit = None
                if near[k].any():
                    dirs = [(0, -1) if f < 0.3 else (0, 1) if f > 0.7 else (0,) for f in fr[k]]
                    for dx in dirs[0]:
                        for dy in dirs[1]:
                            for dz in dirs[2]:
                                k2 = (rk[k], (b[0] + dx, b[1] + dy, b[2] + dz))
                                e = tab.get(k2)
                                if e is not None and abs(e[1] - cen[k]).max() < mt:
                                    hit = (k2, e)
                                    break
                            if hit:
                                break
                        if hit:
                            break
                else:
                    e = tab.get((rk[k], b))
                    if e is not None and abs(e[1] - cen[k]).max() < mt:
                        hit = ((rk[k], b), e)
                sup = (i, int(sa[k]), int(sb[k]), float(ev[k]), bool(an[k]))
                kk = None
                if hit:
                    k2, e = hit
                    if e[4] is DEAD:
                        continue
                    # 位置取几个依据的加权平均（图纸的补偿 / 间隙会让每个依据差零点几毫米）
                    # 非直角那条边的位置不准（齿根的画法各家不同），有直角的依据时以直角为准
                    w0 = sum(u[3] * (0.03 if u[4] else 1.0) for u in e[3])
                    w1 = ev[k] * (0.03 if an[k] else 1.0)
                    c2 = (e[1] * w0 + cen[k] * w1) / (w0 + w1)
                    M2 = e[2].copy()
                    M2[:3, 3] += c2 - e[1]
                    tab[k2] = (e[0] + float(ev[k]), c2, M2, e[3] + (sup,), e[4])
                    kk = k2
                else:
                    kk = (rk[k], b)
                    while kk in tab:                       # 同一格里已经有另一种摆法：换个格子号存
                        kk = (rk[k], kk[1] + (0,))
                    tab[kk] = (float(ev[k]), cen[k], W[k], (sup,), None)
                s.idx.setdefault((i, sup[1]), []).append((q, kk))

    def is_open(self, s, i, c, k):
        st = self.m.st[c][k]
        return s.got.get((i, k), 0) < 0.8 * st.n

    # ------------------------------------------------------------ 特征

    def evaluate(self, s: State, q, es):
        """同一类板的一批候选，对已装好的板逐块检查（只补算新装的板）。返回每个候选的累计量，穿透的是 DEAD。

        累计量：(算过几块, 咬合点, 没对上, 咬合的板数, 覆盖率最小值, 整条对上的条数, 半槽条数, 贴着的板数, 两端对齐, 差整板厚, 对不齐,
                 半槽齐平的头数, 半槽不齐的头数, 半槽两头一共差几毫米, 和平行的板卡带对齐的比例, 最近的平行板隔多远, 和它的投影重合度, 咬合明细)
        """
        m, P = self.m, self.P
        n = len(s.order)
        out = [None] * len(es)
        todo = {}
        for i, e in enumerate(es):
            ag = e[4]
            if ag is DEAD:
                out[i] = DEAD
            elif ag is not None and ag[0] == n:
                out[i] = ag
            else:
                todo.setdefault(0 if ag is None else ag[0], []).append(i)
        pl = m.rp[q]
        for k0, idx in todo.items():
            Ms = np.stack([es[i][2] for i in idx])
            C = np.einsum('kij,jc->kic', Ms[:, :3], pl.corners)
            lo, hi = C.min(2), C.max(2)
            acc = [list(es[i][4][1:17]) + [list(es[i][4][17])] if es[i][4] else [0, 0, 0, 1.0, 0, 0, 0, 0, 0, 0, 0, 0, 0.0, 0.0, math.inf, 0.0, []] for i in idx]
            live = np.ones(len(idx), bool)
            for j in s.order[k0:]:
                bj = s.boxes[j]
                self._align(acc, live, m.cls[j], s.pose[j], q, Ms)
                near = live & ~((lo > bj[1] + 0.25).any(1) | (bj[0] > hi + 0.25).any(1))
                ks = np.flatnonzero(near)
                if len(ks) == 0:
                    continue
                cj = m.cls[j]
                self.work += 3.0 * len(ks)
                pen, cnt, mis, la, lb = pair_eval_many(m.rp[cj], s.pose[j], pl, Ms[ks])
                bad = pen > P['pen_max']
                live[ks[bad]] = False
                hit = np.flatnonzero(~bad & (cnt > 0))
                for k in ks[~bad & (cnt == 0)]:
                    acc[k][6] += 1
                if len(hit) == 0:
                    continue
                tl = [0.4 if abs(float(s.pose[j][:3, 2] @ Ms[k][:3, 2])) < 0.02 else max(0.4, 0.42 * pl.t) for k in ks[hit]]
                sa, sb = m.strips_at(cj, la[hit], tl), m.strips_at(q, lb[hit], tl)
                Mj = s.pose[j]
                for h, a, b in zip(hit, sa, sb):
                    k = ks[h]
                    c = int(cnt[h])
                    A = acc[k]
                    na = m.SN[cj][a] if a >= 0 else c
                    nb = m.SN[q][b] if b >= 0 else c
                    cv = min(1.0, c / max(1, min(na, nb)))
                    A[0] += c
                    A[1] += int(mis[h])
                    A[2] += 1
                    A[3] = min(A[3], cv)
                    if a >= 0 and b >= 0:
                        A[4] += cv > 0.97
                        if m.SK[cj][a] and m.SK[q][b]:
                            A[5] += 1
                            (da, ra), (db, rb) = m.SDR[cj][a], m.SDR[q][b]
                            if min(da, ra, db, rb) > 0:
                                for r in (abs(da - rb), abs(db - ra)):
                                    A[10] += r < 0.5
                                    A[11] += r > 1.2
                                    A[12] += min(float(r), 1.5)
                        if m.SG[cj][a] and m.SG[q][b]:
                            self._ends(A, cj, a, Mj, q, b, Ms[k], pl.t)
                    A[16].append((j, c, int(a), int(b)))
            for k, i in enumerate(idx):
                A = acc[k]
                out[i] = (n, *A[:16], tuple(A[16])) if live[k] else DEAD
        return out

    def _align(self, acc, live, cj, Mj, q, Ms):
        """和已装好的平行板比：自己的卡带有几成和它的卡带正对着。以后装的板要同时卡进这两块，正对着才装得上（格架的两排槽、柜子的两块侧板）。"""
        m = self.m
        z = Mj[:3, 2]
        ks = np.flatnonzero(live & (np.abs(Ms[:, :3, 2] @ z) > 0.999))
        if not len(ks):
            return
        h = np.abs((Ms[ks] @ m.rp[q].cen)[:, :3] @ z - float((Mj @ m.rp[cj].cen)[:3] @ z))
        far = h > 0.9 * m.rp[q].t
        ks, h = ks[far], h[far]
        if not len(ks):
            return
        # 离得最近的平行板：投影重合多少（曲面切片、对面的墙、上下层板，样子应该差不多，也不会错开）
        nr = np.flatnonzero(h < np.array([acc[k][14] for k in ks]) - 0.5)
        if len(nr):
            for k, v, d in zip(ks[nr], m.overlap(cj, Mj, q, Ms[ks[nr]]), h[nr]):
                acc[k][14], acc[k][15] = float(d), float(v)
        ua, ub = m.SA[cj], m.SA[q]
        na, nb = int(ua.sum()), int(ub.sum())
        if not na or not nb:
            return
        R, pa, pb = Ms[ks][:, :3, :2], m.SP[cj][ua], m.SP[q][ub]
        Wa, Va = pa @ Mj[:3, :2].T + Mj[:3, 3], m.SV[cj][ua] @ Mj[:3, :2].T
        Wb = np.einsum('kij,bj->kbi', R, pb) + Ms[ks][:, None, :3, 3]
        Vb = np.einsum('kij,bj->kbi', R, m.SV[q][ub])
        D = Wb[:, :, None] - Wa[None, None]
        D = D - (D @ z)[..., None] * z
        c = np.einsum('kbi,ai->kba', Vb, Va)
        al = np.einsum('kbai,ai->kba', D, Va)
        perp = np.linalg.norm(D - al[..., None] * Va, axis=3)
        sa, sb = m.SK[cj][ua], m.SK[q][ub]
        both = sb[:, None] & sa[None]
        none = ~sb[:, None] & ~sa[None] & (m.SN[q][ub][:, None] == m.SN[cj][ua][None]) & (np.abs(m.SL[q][ub][:, None] - m.SL[cj][ua][None]) < 0.6)
        ok = (perp < 0.5) & ((both[None] & (c > 0.99)) | (none[None] & (np.abs(c) > 0.99) & (np.abs(al) < 0.5)))
        for k, v in zip(ks, ok.any(2).sum(1) / min(na, nb)):
            acc[k][13] = max(acc[k][13], min(1.0, float(v)))

    def _ends(self, A, cj, a, Mj, q, b, Mq, t):
        """两条边沿交线方向的两端：齐平 / 差一个板厚（被第三块板盖住）/ 对不齐。"""
        m = self.m
        ua, ub = m.SU[cj][a], m.SU[q][b]
        oa, ob = m.SO[cj][a], m.SO[q][b]
        d = Mj[:3, 0] * ua[0] + Mj[:3, 1] * ua[1]
        za, zb = m.rp[cj].t / 2, t / 2
        pa = float(d @ (Mj[:3, 0] * oa[0] + Mj[:3, 1] * oa[1] + Mj[:3, 2] * za + Mj[:3, 3]))
        pb = float(d @ (Mq[:3, 0] * ob[0] + Mq[:3, 1] * ob[1] + Mq[:3, 2] * zb + Mq[:3, 3]))
        sg = float(d @ (Mq[:3, 0] * ub[0] + Mq[:3, 1] * ub[1]))
        ea, eb = m.SE[cj][a], m.SE[q][b]
        a0, a1 = pa + ea[0], pa + ea[1]
        b0, b1 = (pb + eb[0], pb + eb[1]) if sg > 0 else (pb - eb[1], pb - eb[0])
        for r in (abs(a0 - b0), abs(a1 - b1)):
            k = round(r / t)
            if abs(r - k * t) < 0.36 and k <= 2:
                if k == 0:
                    A[7] += 1
                else:
                    A[8] += 1
            else:
                A[9] += 1

    def feats(self, s: State, q, e, ag):
        m = self.m
        _k, tot, miss, ns, cmin, full, slot, touch, e0, e1, e2, seq, sbad, serr, ali, par, lap, who = ag
        pl, M = m.rp[q], e[2]
        bx = pl.aabb(M)
        z = np.abs(M[:3, 2])
        na = int(z.argmax())
        fin = fn = 0
        for a in range(3):
            pa = s.planes[a]
            l, h = _q(bx[0][a]), _q(bx[1][a])
            k = (l in pa or l + 1 in pa or l - 1 in pa) + (h in pa or h + 1 in pa or h - 1 in pa)
            if a == na and z[na] > 0.99:
                fn += k
            else:
                fin += k
        d0 = float(np.linalg.norm(s.hi - s.lo))
        d1 = float(np.linalg.norm(np.maximum(s.hi, bx[1]) - np.minimum(s.lo, bx[0])))
        c = (M @ pl.cen)[:3]
        inside = float(((c > s.lo - 0.1) & (c < s.hi + 0.1)).all())
        nr = max(1, m.nr[q])
        used = {w[3] for w in who if w[3] >= 0}
        nopen = sum(1 for k, st in enumerate(m.st[q]) if k not in used and st.n >= 2)
        return np.array([1.0, tot, math.sqrt(tot), ns, max(0, ns - 1), miss, min(1.0, tot / nr), cmin, full, fin, fn,
                         math.log(max(d1 / max(d0, 1e-6), 1.0)), inside, float(tot <= 1), slot, min(touch, 4),
                         min(nopen, 8), e0, e1, e2, min(seq, 8), min(sbad, 8), serr / max(1, slot), ali, float(par < 1e9), lap])

    # ------------------------------------------------------------ 一步

    def rough(self, e, q):
        return math.sqrt(e[0]) + 2.5 * (len(e[3]) - 1) + 4.0 * min(1.0, e[0] / max(2, self.m.nr[q]))

    def alive(self, s: State, slot):
        """能接到这个空位的全部候选（没被判穿透、那类板还有剩）。"""
        out = []
        first = len(s.order) == 1
        seen = set()
        for q, key in s.idx.get(slot, ()):
            if not s.left.get(q) or (q, key) in seen:
                continue
            seen.add((q, key))
            e = s.cand[q].get(key)
            if e is None or e[4] is DEAD:
                continue
            if first and e[1][2] < 0:                     # 只有一块板时朝上朝下互为镜像，只留一种
                continue
            out.append((self.rough(e, q), q, key, e))
        out.sort(key=lambda v: -v[0])
        return out

    def check(self, s: State, al):
        """精确检查一批候选 [(粗分, 类, 指纹, 候选)]：返回不穿透的 [(分数, 类, 指纹, 候选, 特征, 累计量)]。"""
        by = {}
        for _r, q, key, e in al:
            by.setdefault(q, []).append((key, e))
        out = []
        for q, lst in by.items():
            ags = self.evaluate(s, q, [e for _k, e in lst])
            tab = s.cand[q]
            for (key, e), ag in zip(lst, ags):
                if ag is DEAD or ag[3] == 0:
                    tab[key] = (e[0], e[1], e[2], e[3], DEAD)
                    continue
                if ag is not e[4]:
                    e = (e[0], e[1], e[2], e[3], ag)
                    tab[key] = e
                f = self.feats(s, q, e, ag)
                out.append((float(self.w @ f), q, key, e, f, ag))
        return out

    def slots(self, s: State, full=False):
        """空位按「看起来有多确定」排序，逐个把候选查全，算出概率。返回 [(最大概率, 空位, [候选...], 概率分母)]。"""
        P = self.P
        m = self.m
        self.expand(s)
        pre = []
        for slot in s.idx:
            j, a = slot
            if not self.is_open(s, j, m.cls[j], a):
                continue
            al = self.alive(s, slot)
            if not al:
                continue
            top = al[0][0]
            z = sum(math.exp(1.6 * (v[0] - top)) for v in al[:60])
            pre.append((1 / z * min(1.0, top / 6.0), slot, al))
        pre.sort(key=lambda v: -v[0])
        out = []
        for pr, slot, al in pre[:(40 if full else P['slots'])]:
            ok = self.check(s, al[:P['per_slot']])
            if not ok:
                continue
            ok.sort(key=lambda o: -o[0])
            tot = 1.0 + sum(math.exp(min(30.0, o[0])) for o in ok)
            # 这个空位有多确定：同一块板占同一个位置、同时卡进两块以上的板、只是正放 / 反放、前后掉头，分数又和第一名完全一样的几种摆法，
            # 本来就分不出来（交给后面的摆正），只算一种。不然它们互相摊薄，一个明明最好的空位会排到一个「只有一种摆法」
            # 但差得多的空位后面（Arcade 的底板）。位置不一样的并列摆法照旧分开算：那是真的不确定。
            e1 = math.exp(min(30.0, ok[0][0]))
            q0 = ok[0][1]
            b0 = m.rp[q0].aabb(ok[0][3][2])
            same = lambda o: (o[1] == q0 and o[0] >= ok[0][0] - 1e-6 and ok[0][5][3] >= 2                  # noqa: E731
                              and all(np.abs(x - y).max() < 1.2 * m.rp[q0].t for x, y in zip(m.rp[q0].aabb(o[3][2]), b0)))
            p1 = e1 / (1.0 + e1 + sum(math.exp(min(30.0, o[0])) for o in ok[1:] if not same(o)))
            out.append((p1, slot, ok, tot))
            if not full and p1 > P['sure']:
                break
        out.sort(key=lambda v: -v[0])
        return out

    def step(self, s: State):
        P = self.P
        self.work += 30.0
        g = self.slots(s)
        if not g:
            return []
        _p, slot, ok, tot = g[0]
        p1 = math.exp(min(30.0, ok[0][0])) / tot
        out = []
        T = P['temp']
        for sc, q, ck, e, f, ag in ok[:P['branch']]:
            p = math.exp(min(30.0, sc)) / tot
            if out and (p / p1) ** (1 / T) < P['p_cut'] * 1.5:
                break
            n = s.copy()
            i = n.left[q].pop(0)
            n.lp += math.log(max(p, 1e-12))
            n.conf[i] = p
            n.ev += ag[1]
            n.cand[q].pop(ck, None)
            self._place(n, i, q, e[2], ag[-1])
            out.append(n)
        return out

    def _sym_root(self, c0):
        S = np.stack([inv_rigid(x) for x in self.m.sym[c0]])
        self.G = np.concatenate([S, S])
        self.nS = len(S)
        self.tr = self.m.rp[c0].t

    def _code(self, c, M):
        """这块板在每一种「根板自身对称 × 整体镜像」下的指纹。"""
        W = self.G @ M
        k = self.nS
        # 后一半：整体按根板中面照镜子；每块板照完等于原来那块翻个面
        W[k:, 2, :3] *= -1
        W[k:, 2, 3] = self.tr - W[k:, 2, 3]
        W[k:, :3, 3] += W[k:, :3, 2] * self.m.rp[c].t
        W[k:, :3, 2] *= -1
        rk, cen = self.m.keys(W, c)
        q = np.round(cen * 1.2 + 0.11).astype(int).tolist()
        return [(c, r, x[0], x[1], x[2]) for r, x in zip(rk, q)]

    def canon(self, s: State):
        """状态指纹：换装的顺序、一样的板互换、整体镜像、根板自身对称，都算同一个；板原地翻面 / 转向算不同。"""
        return min(tuple(sorted(col)) for col in zip(*s.code))

    def lose(self, st):
        P = self.P
        if not st.partner:
            return 0.0
        return P['lose_big'] if st.n >= 4 else P['lose_small'] if st.n >= 2 else P['lose_one'] if st.kind == 'slot' else 0.0

    def doomed(self, s: State):
        """已装好的板上，再也没有候选能接的空位的代价。"""
        m = self.m
        alive = set()
        for q, tab in s.cand.items():
            if not s.left.get(q):
                continue
            for e in tab.values():
                if e[4] is not DEAD:
                    for u in e[3]:
                        alive.add((u[0], u[1]))
        cost = 0.0
        for (i, k), got in s.got.items():
            st = m.st[m.cls[i]][k]
            if got < 0.8 * st.n and (i, k) not in alive:
                cost += self.lose(st) * (1 - got / st.n)
        return cost

    def placed_cost(self, s: State):
        """装上的板里，没接上的每条卡榫的代价。"""
        m = self.m
        cost = 0.0
        for (i, k), got in s.got.items():
            st = m.st[m.cls[i]][k]
            cost += self.lose(st) * max(0.0, 1 - got / (0.95 * st.n))
        return cost

    def alone(self, i):
        """一块板单独剩下的代价：它的卡榫全都没接上。"""
        return max(3.0, sum(self.lose(st) for st in self.m.st[self.m.cls[i]])) if self.m.nr[self.m.cls[i]] else 0.0

    def final_score(self, s: State):
        """这一件的分数：装上的每一步的概率 − 没接上的卡榫的代价 − 剩下的板（还要另外拼）每块一点点。"""
        left = sum(len(v) for c, v in s.left.items() if self.m.nr[c] > 0)
        s.cost = self.placed_cost(s)
        return s.lp - s.cost - self.P['split'] * left + self.P['face'] * (2 * max(_same_side(self.m, s)) - 1)

    def run(self, root, pool):
        return self.search(self.start(root, pool))

    def search(self, s0):
        """束搜索：从状态 s0 一块一块往上装，返回装不下去时的各种结果（好的在前）。"""
        beam = [s0]
        done = []
        while beam:
            nxt = {}
            for s in beam:
                ch = self.step(s) if self.work < self.lim else []
                if not ch:
                    s.fin = self.final_score(s)
                    done.append(s)
                    continue
                for n in ch:
                    k = self.canon(n)
                    o = nxt.get(k)
                    if o is None or n.lp > o.lp:
                        nxt[k] = n
            lst = sorted(nxt.values(), key=lambda s: -s.lp)[:2 * self.P['beam']]
            if len(lst) > 1:
                for s in lst:
                    self.expand(s)
                    s.fin = s.lp - self.doomed(s)
                lst.sort(key=lambda s: -s.fin)
            beam = lst[:self.P['beam']]
        done.sort(key=lambda s: -s.fin)
        return done


def explore(sr: Search, left, rounds):
    """在剩下的板里摸索一件：先快速拼一遍；还有不少卡榫没接上时，换起点、放宽分叉再试。返回候选装法（好的在前）。"""
    model = sr.m
    base = dict(model.P)
    cand = [i for i in left if model.nr[model.cls[i]] > 0]
    if len(cand) < 2:
        return []
    # 起点：卡榫多的板。板中间的一排排孔按两倍算：别的板都要插进来，它最能定住整体（Arcade 的侧板、格架的侧墙）
    inner = [sum(x.n for x in st if not x.edge and x.kind != 'slot' and x.n >= 2) for st in model.st]
    cand.sort(key=lambda i: (-(model.nr[model.cls[i]] + inner[model.cls[i]]), -model.plates[i].gross))
    roots, seen = [], set()
    for r in cand:
        if model.cls[r] not in seen:
            seen.add(model.cls[r])
            roots.append(r)
    pool = []
    try:
        for k, cfg in enumerate(ROUNDS[:rounds]):
            cfg = dict(cfg)
            nroot = cfg.pop('roots')
            model.P.update(cfg)
            for r in roots[:nroot]:
                pool += [s for s in sr.run(r, left)[:8] if len(s.pose) >= 2]
                if sr.work > sr.lim or any(s.cost < 0.5 and len(s.pose) == len(cand) for s in pool):
                    break                             # 没算力了，或者已经全部严丝合缝
            model.P.update(base)
            if not pool and k == 0:                       # 起点那块板谁也接不上：换别的起点
                for r in roots[1:7]:
                    pool += [s for s in sr.run(r, left)[:8] if len(s.pose) >= 2]
                    if pool:
                        break
            pool.sort(key=lambda s: -s.fin)
            if not pool or pool[0].cost < model.P['good'] or sr.work > sr.lim:
                break
    finally:
        model.P.update(base)
    return pool


def extend(sr: Search, fixed, left, rounds):
    """接着已经摆好的板往下装：先快速试，没接上的卡榫还多就放宽分叉再试。"""
    model = sr.m
    base = dict(model.P)
    pool = []
    try:
        for cfg in ROUNDS[:rounds]:
            cfg = {k: v for k, v in cfg.items() if k != 'roots'}
            model.P.update(cfg)
            pool += sr.search(sr.start_with(fixed, left))[:8]
            model.P.update(base)
            pool.sort(key=lambda s: -s.fin)
            if not any(len(v) for c, v in pool[0].left.items() if model.nr[c] > 0) or sr.work > sr.cap:
                break
    finally:
        model.P.update(base)
    return pool


def assemble(model: Model, weights=None, rounds=None, fixed=None):
    """整套板：拼成一件或者几件，取总分最高的。返回 ([每一件的状态], 搜索器)。fixed：已经摆好、不许动的板。"""
    sr = Search(model, weights)
    rounds = rounds or model.P['rounds']
    memo = {}

    def solve(left, depth):
        key = tuple(left)
        if key in memo:
            return memo[key]
        rest_cost = -sum(sr.alone(i) for i in left)
        best = (rest_cost, [])
        if sr.work < sr.cap:
            sr.lim = sr.work + 0.75 * (sr.cap - sr.work)
            pool = explore(sr, left, rounds if depth == 0 else min(rounds, 2))
            sr.lim = sr.cap
            tried = set()
            for s in pool:
                ids = frozenset(s.pose)
                if ids in tried:
                    continue
                tried.add(ids)
                sub = solve([i for i in left if i not in s.pose], depth + 1)
                tot = s.lp - s.cost + sub[0]
                if tot > best[0]:
                    best = (tot, [s] + sub[1])
                if len(tried) >= (model.P['alts'] if depth == 0 else 1) or s.cost < 1.0 or (s.cost < model.P['good'] and sub[0] > -3):
                    break
            if depth == 0:
                sr.last = pool
        memo[key] = best
        return best

    everything = list(range(len(model.plates)))
    if fixed:
        pool = extend(sr, fixed, everything, rounds)
        sr.last = pool
        best = None
        for s in pool[:model.P['alts']]:
            sub = solve([i for i in everything if i not in s.pose], 1)
            if best is None or s.lp - s.cost + sub[0] > best[0]:
                best = (s.lp - s.cost + sub[0], [s] + sub[1])
        sr.total = best[0]
        return best[1][:1] + sorted(best[1][1:], key=lambda s: -len(s.pose)), sr
    tot, groups = solve(everything, 0)
    sr.total = tot
    groups.sort(key=lambda s: -len(s.pose))
    return groups, sr


# ------------------------------------------------------------------ 摆正、排开

_FLAT_WORDS = {"bottom", "top", "base", "floor", "lid", "shelf", "horizontal", "底板", "顶板", "层板", "盖"}
_STAND_WORDS = {"left", "right", "front", "back", "wall", "side", "vertical", "侧板", "前板", "后板", "左侧板", "右侧板"}


def _mirror(M: np.ndarray, t: float) -> np.ndarray:
    """整组照镜子（z → −z）以后这块板的位置：实体就是原来那块翻个面，仍然是刚体变换。"""
    Z = np.diag([1.0, 1.0, -1.0, 1.0])
    F = np.diag([1.0, 1.0, -1.0, 1.0])
    F[2, 3] = t
    return Z @ M @ F


def _flips(p: Plate) -> np.ndarray:
    """一块板原地翻面（正反对调）的几种转法，绕外接矩形的中心；正方形的板多两种。"""
    (cx, cy), w = (p.lo + p.hi) / 2, p.hi - p.lo
    out = [[[-1, 0, 0, 2 * cx], [0, 1, 0, 0]], [[1, 0, 0, 0], [0, -1, 0, 2 * cy]]]
    if abs(w[0] - w[1]) < 0.3:
        out += [[[0, 1, 0, cx - cy], [1, 0, 0, cy - cx]], [[0, -1, 0, cx + cy], [-1, 0, 0, cx + cy]]]
    return np.array([F + [[0, 0, -1, p.t], [0, 0, 0, 1]] for F in out], float)


def _can_flip(model: Model, c: int) -> bool:
    """这类板翻个面以后，每条卡带是不是都落在一条一模一样的卡带上（提手孔、刻字这些不管）。是的话图纸面朝哪边都拼得上。"""
    r = model.free.get(c)
    if r is None:
        st = [s for s in model.st[c] if s.partner and s.cells]
        rows = [np.array([(*(s.o + s.u * q), float(on)) for q, _w, on in s.cells]) for s in st]
        r = False
        for F in _flips(model.rp[c]):
            hit = 0
            for x in rows:
                y = np.c_[x[:, :2] @ F[:2, :2].T + F[:2, 3], x[:, 2]]
                hit += any(len(z) == len(y) and min(np.abs(y - z).max(), np.abs(y - z[::-1]).max()) < 0.3 for z in rows)
            if hit == len(rows):
                r = True
                break
        model.free[c] = r
    return r


def _facing(plates, mats) -> np.ndarray:
    """每块板图纸那一面的朝向：1 朝外，−1 朝里，0 = 两边都有别的板（隔板）。"""
    C = np.concatenate([M[:3] @ p.corners for p, M in zip(plates, mats)], axis=1)
    N = np.array([M[:3, 2] for M in mats])
    D = N @ C - np.array([float(M[:3, 2] @ (M @ p.cen)[:3]) for p, M in zip(plates, mats)])[:, None]
    n, t = len(plates), 1.7 * plates[0].t
    D[np.repeat(np.arange(n), 8).reshape(n, 8), np.arange(8 * n).reshape(n, 8)] = 0.0       # 自己不算
    up, down = D.max(1) > t, D.min(1) < -t
    return np.where(up & ~down, -1, np.where(down & ~up, 1, 0))


def _sides(model: Model, s: State):
    """每块装上的板：代表板的正面朝哪边（1 朝外，−1 朝里，0 隔板），按类分组。{类: [(板号, 朝向)]}"""
    ids = list(s.pose)
    by = {}
    for i, v in zip(ids, _facing([model.rp[model.cls[i]] for i in ids], [s.pose[i] for i in ids]).tolist()):
        by.setdefault(model.cls[i], []).append((i, v))
    return by


def _same_side(model: Model, s: State) -> tuple[float, float]:
    """整件东西的图纸面最多能做到百分之几统一朝外、统一朝里（按面积）：一样的板可以互换，翻面也拼得上的板两边都算。"""
    tot = out = inn = 0.0
    for c, lst in _sides(model, s).items():
        a = model.rp[c].gross
        up, down = sum(v > 0 for _i, v in lst), sum(v < 0 for _i, v in lst)
        tot += a * (up + down)
        if _can_flip(model, c):
            out, inn = out + a * (up + down), inn + a * (up + down)
        else:
            k = sum(model.to_member[i][2, 2] > 0 for i, _v in lst)      # 图纸面和代表板同向的有几块
            n = len(lst) - k
            out, inn = out + a * (min(up, k) + min(down, n)), inn + a * (min(up, n) + min(down, k))
    return (out / tot, inn / tot) if tot > 0 else (1.0, 1.0)


def settle(model: Model, s: State) -> State:
    """一样的板互换位置，让图纸面尽量统一朝一边（左右侧板轮廓一样、图纸上互为镜像，谁在左谁在右只有这一个线索）。"""
    out, inn = _same_side(model, s)
    g = 1 if out >= inn else -1
    to = {i: i for i in s.pose}                                # 原来是 i 的位置 → 换成谁
    for c, lst in _sides(model, s).items():
        z = {i: 1 if model.to_member[i][2, 2] > 0 else -1 for i, _v in lst}
        if len(set(z.values())) < 2 or _can_flip(model, c):
            continue
        rest = [i for i, _v in lst]
        new = {i: i for i, v in lst if v and z[i] == v * g}     # 已经对的不动
        rest = [i for i in rest if i not in new]
        for i, v in sorted(lst, key=lambda q: (q[1] == 0, q[0])):
            if i not in new:
                k = next((k for k in rest if v and z[k] == v * g), i if i in rest else rest[0])
                new[i] = k
                rest.remove(k)
        to.update(new)
    if all(k == v for k, v in to.items()):
        return s
    n = s.copy()
    n.cost, n.fin = s.cost, s.fin
    for f in ('pose', 'boxes', 'conf'):
        setattr(n, f, {to[i]: v for i, v in getattr(s, f).items()})
    n.order = [to[i] for i in s.order]
    n.links = [(to[i], to[j], k) for i, j, k in s.links]
    n.got = {(to[i], k): v for (i, k), v in s.got.items()}
    return n


def _upright(plates, poses: dict[int, np.ndarray], labels: list[str], up=None, mute=()) -> dict[int, np.ndarray]:
    """给整组找一个「正着放」的朝向。up：只许这几个方向朝上；mute：这几块板图纸的 y 方向不算数。在 6 个轴向里选「上」，按分数：
      1. 立着的板在图纸上是不是正着画的（图纸的 y 方向大多就是「上」，按面积加权）；
      2. 最下面有一块平躺的板当底；顶上没有板（开口朝上）再加一点；
      3. 没有任何一块板的板面朝着这个方向（塔、管子），立起来；
      4. 板的名字（bottom / top / shelf 应该平躺，left / right / front / back 应该立着）——有名字时这一条分量最重。
    """
    area = {i: plates[i].gross for i in poses}
    t = max(plates[i].t for i in poses)

    # 先把坐标轴对到「和最多的板对齐」的那块板上（起点板可能是斜着的）
    def aligned(i):
        R = poses[i][:3, :3]
        hit = [j for j, Mj in poses.items() if np.abs(R.T @ Mj[:3, 2]).max() > 0.999]
        return len(hit), round(sum(area[j] for j in hit), 3), area[i], -i
    big = max(poses, key=aligned)
    A = np.eye(4)
    A[:3, :3] = poses[big][:3, :3].T
    poses = {i: A @ M for i, M in poses.items()}
    up = None if up is None else [A[:3, :3] @ v for v in up]
    mid = {i: (M @ np.c_[plates[i].V, np.full(len(plates[i].V), plates[i].t / 2), np.ones(len(plates[i].V))].T)[:3] for i, M in poses.items()}
    pts = np.concatenate(list(mid.values()), axis=1)
    lo, hi = pts.min(1), pts.max(1)
    total = sum(area.values()) or 1.0
    words = {i: set((labels[i] or "").lower().replace("_", " ").split()) for i in poses}
    best = None
    for axis in range(3):
        for sign in (-1.0, 1.0):                              # sign：「下」在这个轴的哪一头
            if up is not None and not any(-sign * v[axis] > 0.9 for v in up):
                continue
            vote = sum(area[i] * float(-sign * M[axis, 1]) for i, M in poses.items() if abs(M[axis, 2]) < 0.1 and i not in mute)

            def cover(side: float) -> float:
                edge = lo[axis] if side < 0 else hi[axis]
                return max([area[i] for i, M in poses.items()
                            if abs(abs(M[axis, 2]) - 1) < 1e-3 and abs(mid[i][axis].mean() - edge) <= 1.5 * t], default=0.0)
            bottom, top = cover(sign), cover(-sign)
            hint = 0.0
            half = (lo[axis] + hi[axis]) / 2.0
            for i, M in poses.items():
                flat, stand = words[i] & _FLAT_WORDS, words[i] & _STAND_WORDS
                if bool(flat) == bool(stand):
                    continue
                lying, standing = abs(abs(M[axis, 2]) - 1) < 1e-3, abs(M[axis, 2]) < 0.1
                share = area[i] / total
                hint += 2.0 * share * (1.0 if (lying if flat else standing) else -1.0)
                if lying and flat:
                    below = (mid[i][axis].mean() - half) * sign > 0
                    if words[i] & {"bottom", "base", "floor", "底板"}:
                        hint += share * (1.0 if below else -1.0)
                    elif words[i] & {"top", "lid", "顶板", "盖"}:
                        hint += share * (-1.0 if below else 1.0)
            free = 0.3 if all(abs(M[axis, 2]) < 0.9 for M in poses.values()) else 0.0
            score = vote / total + (0.25 if bottom > 0 else 0.0) + (0.1 if bottom > 0 and top == 0 else 0.0) + free + hint
            key = (round(score, 6), bottom, -(hi[axis] - lo[axis]))
            if best is None or key > best[0]:
                best = (key, axis, sign)
    _k, axis, sign = best
    down = np.zeros(3)
    down[axis] = sign
    R = _turn(down, np.array([0.0, 0.0, -1.0]))
    p2 = R @ pts
    if np.ptp(p2[1]) > np.ptp(p2[0]) + 1e-6:                    # 长边沿 x
        R = np.array([[0.0, 1.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 0.0, 1.0]]) @ R
        p2 = R @ pts
    R, p2 = low_front(R, p2)
    T = np.eye(4)
    T[:3, :3] = R
    T[:3, 3] = -p2.min(1) - t / 2.0                            # 和配方一样：外表面在 -t
    return {i: T @ M for i, M in poses.items()}


def low_front(R, pts):
    """矮的一边朝前（台阶架、斜口盒、挂墙的架子都是后面高）：前后一样高的不动。pts = R @ 原来的点 (3, n)。"""
    y, z = pts[1], pts[2]
    d, h = np.ptp(y), np.ptp(z)
    front, back = z[y < y.min() + 0.2 * d].max(), z[y > y.max() - 0.2 * d].max()
    if front > back + 0.08 * h:
        Z = np.diag([-1.0, -1.0, 1.0])
        return Z @ R, Z @ pts
    return R, pts


def _turn(a, b):
    """把单位向量 a 转到 b 的最短旋转（罗德里格斯公式）。"""
    if np.allclose(a, b):
        return np.eye(3)
    if np.allclose(a, -b):
        return np.diag([1.0, -1.0, -1.0]) if abs(a[0]) < 0.5 else np.diag([-1.0, -1.0, 1.0])
    v = np.cross(a, b)
    K = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + K + K @ K / (1.0 + float(np.dot(a, b)))


def _face_out(model: Model, poses: dict[int, np.ndarray]) -> dict[int, np.ndarray]:
    """对称的板有几种装法都一样咬合：挑图纸那一面朝外、图纸的上边朝上的那种（刻字不会朝里 / 倒着）。"""
    P = model.plates
    c = sum(P[i].gross * (M @ P[i].cen)[:3] for i, M in poses.items()) / sum(P[i].gross for i in poses)
    out = {}
    for i, M in poses.items():
        G = model.to_member[i]
        Gi = np.linalg.inv(G)
        best = None
        for S in model.sym[model.cls[i]]:
            N = M @ G @ S @ Gi
            d = float(((N @ P[i].cen)[:3] - c) @ N[:3, 2])
            face = 0.0 if abs(d) < 0.8 * P[i].t else (1.0 if d > 0 else -1.0)
            k = (face, round(float(N[2, 1]), 3), round(float(N[0, 0]), 3))
            if best is None or k > best[0]:
                best = (k, N)
        out[i] = best[1]
    return out


# ------------------------------------------------------------------ 卡榫配对表（换个尺寸也认得出来的编号）

def strip_rank(model: Model, i: int) -> dict[int, int]:
    """板 i 的每条卡带 → 它在这块板上排第几（按方向、位置）。同一个模型换了尺寸，编号不变，可以互相参考。"""
    c, T = model.cls[i], model.to_member[i]
    L = []
    for k, s in enumerate(model.st[c]):
        q = s.o + s.u * (s.s[0] + s.s[-1]) / 2
        p = (T @ np.array([q[0], q[1], 0.0, 1.0]))[:2]
        d = T[:2, :2] @ s.u
        a = round(math.degrees(math.atan2(d[1], d[0])) % 180) % 180
        r = math.radians(a)
        L.append((a, round(float(-math.sin(r) * p[0] + math.cos(r) * p[1]), 1), round(float(math.cos(r) * p[0] + math.sin(r) * p[1]), 1), k))
    L.sort()
    return {k: n for n, (_a, _o, _s, k) in enumerate(L)}


def orbits(model: Model, c: int) -> list[int]:
    """类 c 的卡带按板自身的对称归组：对称位置上的卡带算同一条。"""
    st = model.st[c]
    lab = list(range(len(st)))
    for S in model.sym[c]:
        for i, s in enumerate(st):
            p = (S @ np.array([s.o[0] + s.u[0] * s.s[0], s.o[1] + s.u[1] * s.s[0], 0.0, 1.0]))[:2]
            d = S[:2, :2] @ s.u
            for j, q in enumerate(st):
                if abs(d[0] * q.u[1] - d[1] * q.u[0]) < 0.01 and abs(q.u[0] * (p[1] - q.o[1]) - q.u[1] * (p[0] - q.o[0])) < 0.3:
                    a, b = lab[i], lab[j]
                    if a != b:
                        lab = [min(a, b) if x in (a, b) else x for x in lab]
    return lab


def joint_pairs(model: Model, groups: list[State], rank=True) -> set:
    """拼好的结果里，哪块板的第几条卡带配哪块板的第几条：{((i, a), (j, b))}。rank=False 时用内部的卡带号。"""
    rk = [strip_rank(model, i) if rank else {k: k for k in range(len(model.st[model.cls[i]]))} for i in range(len(model.plates))]
    out = set()
    for s in groups:
        ids = list(s.pose)
        for x, i in enumerate(ids):
            for j in ids[x + 1:]:
                if boxes_apart(s.boxes[i], s.boxes[j]):
                    continue
                ci, cj = model.cls[i], model.cls[j]
                _p, c, _m, la, lb = pair_eval_many(model.rp[ci], s.pose[i], model.rp[cj], s.pose[j][None])
                if c[0] > 0:
                    a, b = int(model.strips_at(ci, la)[0]), int(model.strips_at(cj, lb)[0])
                    if a >= 0 and b >= 0:
                        out.add(tuple(sorted(((i, rk[i][a]), (j, rk[j][b])))))
    return out


def trim(model: Model, s: State, floor: float) -> list[State]:
    """只留站得住的板：一块板自己的卡榫有 floor 以上接上了才算。接得最差的先拿掉，拿掉以后别的板也重新算。

    整套板都在手上时，真装好的板卡榫应该差不多都接上；只靠一条边挂着、别的榫头悬空的，多半是放错了地方。
    拿掉以后散成几件的，分成几件返回。"""
    pairs = joint_pairs(model, [s], rank=False)
    own = {i: [(k, st.n) for k, st in enumerate(model.st[model.cls[i]]) if st.partner and st.n >= 2] for i in s.pose}
    on = list(s.order)
    while on:
        hit = {e for p in pairs if p[0][0] in on and p[1][0] in on for e in p}
        fit = {i: sum(min(n, s.got.get((i, k), 0)) for k, n in own[i] if (i, k) in hit) / max(1, sum(n for _k, n in own[i])) if own[i] else 1.0 for i in on}
        worst = min(on, key=lambda i: (fit[i], -on.index(i)))
        if fit[worst] >= floor:
            break
        on.remove(worst)
    if len(on) == len(s.order):
        return [s]
    out = []
    while on:
        part = [on[0]]
        for i in part:
            part += [e[0] for p in pairs if i in (p[0][0], p[1][0]) for e in p if e[0] in on and e[0] not in part]
        on = [i for i in on if i not in part]
        if len(part) >= 2:
            q = s.copy()
            q.cost, q.fin = s.cost, s.fin
            q.order = [i for i in s.order if i in part]
            for d in (q.pose, q.boxes, q.conf):
                for i in [i for i in d if i not in part]:
                    del d[i]
            keep = {e for p in pairs if p[0][0] in part and p[1][0] in part for e in p}
            q.got = {e: (v if e in keep else 0) for e, v in s.got.items() if e[0] in part}
            q.links = [v for v in s.links if v[0] in part and v[1] in part]
            out.append(q)
    return out


def allow_from(model: Model, hint: dict) -> set | None:
    """配对表 → 这套板里允许的卡带配对。板数对不上时不能用（返回 None）；某块板的卡带数变了，这块板不限制。"""
    n = len(model.plates)
    if hint["n"] != n:
        return None
    inv = [{v: k for k, v in strip_rank(model, i).items()} for i in range(n)]
    same = [len(inv[i]) == hint["ns"][i] for i in range(n)]
    orb = [orbits(model, c) for c in range(len(model.rp))]
    out = set()
    for (i, a), (j, b) in hint["pairs"]:
        if not (same[i] and same[j]):
            continue
        ci, cj = model.cls[i], model.cls[j]
        oa, ob = orb[ci][inv[i][a]], orb[cj][inv[j][b]]
        out |= {(ci, x, cj, y) for x in range(len(orb[ci])) if orb[ci][x] == oa for y in range(len(orb[cj])) if orb[cj][y] == ob}
    for i in range(n):
        if not same[i]:
            ci = model.cls[i]
            out |= {(ci, x, cj, y) for x in range(len(model.st[ci])) for cj in range(len(model.rp)) for y in range(len(model.st[cj]))}
    return out or None


def _spots(model: Model, s: State):
    """每块板的位置：[(类, 外轮廓中心, 法线)]。板原地翻面、转向（只有装饰孔不对称）不算换了位置。"""
    return [(model.cls[i], (M @ model.mid[model.cls[i]])[:3], M[:3, 2]) for i, M in s.pose.items()]


def alike(model: Model, a: State, b: State, tol=1.0) -> bool:
    """两种拼法是不是同一个东西（整体移动、转动、照镜子都算同一个）。"""
    A, B = _spots(model, a), _spots(model, b)
    if sorted(x[0] for x in A) != sorted(x[0] for x in B):
        return False
    n = {c: sum(x[0] == c for x in A) for c in {x[0] for x in A}}
    c0 = min(n, key=lambda c: (n[c], len(model.sym[c]), c))
    ref = next(i for i in a.pose if model.cls[i] == c0)
    Z = np.diag([1.0, 1.0, -1.0, 1.0])
    Z[2, 3] = model.rp[c0].t

    def local(L, F):
        return [(c, F[:3, :3] @ p + F[:3, 3], F[:3, :3] @ v) for c, p, v in L]
    P = local(A, inv_rigid(a.pose[ref]))
    for j in b.pose:
        if model.cls[j] != c0:
            continue
        for S in model.sym[c0]:
            F = inv_rigid(b.pose[j] @ S)
            for G in (F, Z @ F):
                Q = local(B, G)
                left = list(range(len(Q)))
                for c, p, v in P:
                    k = next((k for k in left if Q[k][0] == c and np.abs(Q[k][1] - p).max() < tol and abs(float(Q[k][2] @ v)) > 0.99), None)
                    if k is None:
                        break
                    left.remove(k)
                if not left:
                    return True
    return False


def reseat(sr: Search, s: State, i):
    """把板 i 取下来，照着其它板的位置，还有哪些放法卡得一样全：[(分数, 4×4)]，不包括现在这样。"""
    m = sr.m
    q = m.cls[i]
    nb = [(len(m.rel3(m.cls[j], q)[0]), j) for j in {a if b == i else b for a, b, _n in s.links if i in (a, b)}]
    nb = [v for v in nb if v[0]]
    if not nb:
        return []
    rest = State()
    rest.order = [j for j in s.order if j != i]
    rest.pose, rest.boxes = s.pose, s.boxes
    b = [s.boxes[j] for j in rest.order]
    rest.planes = [{_q(v[a]) for x in b for v in x} for a in range(3)]
    rest.lo, rest.hi = np.min([x[0] for x in b], 0), np.max([x[1] for x in b], 0)
    j = min(nb)[1]
    Ms = np.concatenate([s.pose[i][None], np.einsum('ij,kjl->kil', s.pose[j], m.rel3(m.cls[j], q)[0])])
    c, z = Ms @ m.mid[q], Ms[:, :3, 2]
    Ms = Ms[np.r_[True, (np.abs(c[1:, :3] - c[0, :3]).max(1) > 1.0) | (np.abs(z[1:] @ z[0]) < 0.99)]]      # 原地翻面、转向的不算
    # 先粗筛：只看和不平行的板咬合得够不够、穿没穿，够格的才仔细算
    box = np.einsum('kij,jc->kic', Ms[:, :3], m.rp[q].corners)
    lo, hi = box.min(2), box.max(2)
    cnt, live = np.zeros(len(Ms)), np.ones(len(Ms), bool)
    for j in rest.order:
        ks = np.flatnonzero(live & ~((lo > s.boxes[j][1] + 0.25).any(1) | (s.boxes[j][0] > hi + 0.25).any(1)))
        if len(ks):
            pen, got = pair_eval_many(m.rp[m.cls[j]], s.pose[j], m.rp[q], Ms[ks], flat=False)[:2]
            cnt[ks] += got
            live[ks[pen > m.P['pen_max']]] = False
    now = cnt[0]
    es = [(1.0, None, M, (), None) for M in Ms[1:][live[1:] & (cnt[1:] >= max(1, now))]]
    ags = sr.evaluate(rest, q, es) if es else []
    out = [(float(sr.w @ sr.feats(rest, q, e, g)), e[2]) for e, g in zip(es, ags) if g is not DEAD and g[1] >= max(1, now)]
    return sorted(out, key=lambda v: -v[0])


def alternatives(sr: Search, best: State, limit=6, slack=0.5) -> list[State]:
    """和选中的拼法一样说得通的其它拼法（咬合得一样全，只是板的位置不同）：光看轮廓分不出来，要看实物图或者人来挑。

    先从搜索时见过的里面找，再试着把每一块板单独换个地方放。slack：卡榫代价比选中的多这么些以内的也算（有照片可以对照时放宽）。"""
    m, out = sr.m, []

    def add(s):
        if len(out) < limit and not any(alike(m, s, q) for q in [best, *out]):
            out.append(s)
    for s in sorted(sr.last, key=lambda q: q.cost - q.lp):
        if s is not best and len(s.pose) == len(best.pose) and s.cost <= best.cost + slack and s.ev >= (0.97 if slack < 1 else 0.8) * best.ev:
            add(s)
    if len(best.pose) <= 40:
        more = [(v, i, M) for i in best.order for v, M in reseat(sr, best, i)[:4]]
        for _v, i, M in sorted(more, key=lambda v: -v[0])[:12]:
            s = best.copy()
            s.cost, s.fin = best.cost, best.fin
            s.pose[i], s.boxes[i] = M, m.rp[m.cls[i]].aabb(M)
            add(s)
    return out


def thickness_peaks(parts: list[dict], lo=0.8, hi=26.0) -> list[tuple[float, float]]:
    """图纸上的卡榫像是按多厚的板画的：[(板厚, 占短边的比例)]，常见的在前。

    榫头的深度、插孔的宽度都约等于板厚，所以「两头都拐直角的短边」里最常见的几个长度就是候选（榫头的宽度也会混进来，要靠试拼来分）。"""
    L = []
    for p in parts:
        for r in [p.get("outer") or []] + list(p.get("holes") or []):
            r = _sharpen(clean_ring(r), 1.0) if len(r) >= 4 else []
            if len(r) < 4:
                continue
            d = np.roll(r, -1, 0) - r
            q = np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-9)
            e = d / q[:, None]
            k = (np.abs((np.roll(e, 1, 0) * e).sum(1)) < 0.12) & (np.abs((np.roll(e, -1, 0) * e).sum(1)) < 0.12) & (q > lo) & (q < hi)
            L += q[k].tolist()
    left = np.sort(np.array(L))
    out = []
    while len(left) >= max(4, 0.05 * len(L)) and len(out) < 6:
        w = np.maximum(0.12, 0.04 * left)
        v = left[int(np.argmax([(np.abs(left - x) <= y).sum() for x, y in zip(left, w)]))]
        s = np.abs(left - v) <= max(0.12, 0.04 * v)
        out.append((round(float(np.median(left[s])), 2), round(float(s.sum()) / len(L), 3)))
        left = left[~s]
    return out


def find_thickness(parts: list[dict], budget=30000.0) -> tuple[float, dict] | None:
    """不知道板厚（或者设的板厚拼不上）时：把候选板厚挨个试拼一遍，取拼得最全的。返回 (板厚, 拼装结果)。"""
    best = None
    for t, _share in thickness_peaks(parts)[:5]:
        q = solve(parts, t, budget=budget)
        if q is None:
            continue
        k = (round(len(q["poses"]) * q["explained"], 2), q["links"])
        if best is None or k > best[0]:
            best = (k, t, q)
    return best and best[1:]


# ------------------------------------------------------------------ 对外接口

def is_flex(part: dict) -> bool:
    """带活铰链的板（一排密集的平行切缝）要弯起来才能装，不能当平板拼。切缝可能是一条条线，也可能是一个个细长的孔。"""
    if any(j.get("k") == "X" for j in part.get("joints") or []):
        return True
    an = []
    for l in part.get("lines") or []:
        if len(l) >= 2:
            dx, dy = l[-1][0] - l[0][0], l[-1][1] - l[0][1]
            if math.hypot(dx, dy) > 3:
                an.append(round(math.degrees(math.atan2(dy, dx)) % 180) % 180)
    for h in part.get("holes") or []:
        r = np.asarray(h, float)
        if len(r) >= 3:
            w = np.ptp(r, 0)
            if w.min() < 1.0 and w.max() > 6.0:
                an.append(0 if w[0] > w[1] else 90)
    return len(an) >= 16 and max(an.count(a) for a in set(an)) >= 0.8 * len(an)


def _reface(m: Model, poses: dict[int, np.ndarray]) -> dict[int, np.ndarray]:
    """图纸面朝里的外墙，原地翻个面试试：翻完卡榫照样全对得上（卡榫左右对称，只有装饰孔 / 刻字不对称）就翻过来。"""
    ids = list(poses)
    P = m.plates
    out = dict(poses)
    face = _facing([P[i] for i in ids], [poses[i] for i in ids])
    for i in (i for i, f in zip(ids, face) if f < 0 and _can_flip(m, m.cls[i])):
        M, p = out[i], P[i]
        Ms = np.concatenate([M[None], M @ _flips(p)])
        cnt, mis, pen = np.zeros(len(Ms)), np.zeros(len(Ms)), np.zeros(len(Ms))
        for j in ids:
            if j != i and not boxes_apart(p.aabb(M), P[j].aabb(out[j])):
                a, c, x, _la, _lb = pair_eval_many(P[j], out[j], p, Ms)
                cnt, mis, pen = cnt + c, mis + x, np.maximum(pen, a)
        ok = [k for k in range(1, len(Ms)) if cnt[k] >= cnt[0] and mis[k] <= mis[0] and pen[k] <= max(pen[0], 0.1) + 0.05]
        if ok:
            out[i] = Ms[max(ok, key=lambda k: (round(float(Ms[k][2, 1]), 3), -k))]
    return out


def _stand(m: Model, s: State, labels, fixed=()) -> dict[int, np.ndarray]:
    """一件东西摆正：图纸那一面统一朝外、选「上」、对称的板刻字朝外。返回 {板号: 这块板局部 → 世界}。

    有定死的板（fixed）时整件不动，只给后来装上的对称板挑朝外的那一面。"""
    P = {i: M @ np.linalg.inv(m.to_member[i]) for i, M in s.pose.items()}
    if fixed and fixed[0] in P:
        return {i: P[i] if i in fixed else M for i, M in _face_out(m, P).items()}
    out, inn = _same_side(m, s)
    if inn > out:
        P = {i: _mirror(M, m.plates[i].t) for i, M in P.items()}
    return _reface(m, _face_out(m, _upright(m.plates, P, labels)))


def solve(parts: list[dict], t: float, hint: dict | None = None, budget: float | None = None, seeds: dict | None = None, strict: float = 0.0,
          wide: int = 0) -> dict | None:
    """自动装配。parts：[{"outer": [[x, y]...], "holes": [[[x, y]...]...], "label"?, "lines"?, "joints"?}]，t：板厚。

    hint：配对表（同一个模型在别的尺寸下学到的「哪条边配哪条边」，见 scripts/assembly_lab/learn_pairs.py），有就先按它拼。
    seeds：{板下标: 4×4 世界矩阵}，已经摆好、不许动的板，只把剩下的接上去。
    strict：整套板都在手上时用（0.5 左右）：自己的卡榫没接上这么多的板不算装好，拿出来（见 trim）。
    wide：有照片可以对照时用：多给几种拼法（最多这么多种），卡榫接得差一点的也给。
    返回 {"poses": {板下标: 4×4 世界矩阵}, "groups": [[板下标...]...], "fits": [每一件的卡榫接上的比例...], "conf": {板下标: 这一步的把握 0~1},
          "alts": [{板下标: 4×4}...]  第一件东西的其它拼法（一样卡得上，光看轮廓分不出来）, "alt_costs": [代价比选中的多多少...],
          "explained": 装上的板里卡榫接上的比例, "open": 没接上的卡榫条数, "links": 咬合的板对数, "pairs": 配对,
          "hinted": 用没用上配对表}；一块都拼不了时返回 None。
    """
    use, plates = [], []
    for i, p in enumerate(parts):
        if i not in (seeds or {}) and (len(p.get("outer") or []) < 3 or is_flex(p)):
            continue
        q = Plate(p["outer"], p.get("holes"), t, i, p.get("label") or "")
        if q.gross > 1e-3 and len(q.V) >= 3:
            use.append(i)
            plates.append(q)
    if len(plates) < 2:
        return None
    prm = {} if budget is None else {"budget": float(budget)}
    back = {i: k for k, i in enumerate(use)}
    fix = [back[i] for i in seeds or {} if i in back]

    def go(hinted):
        m = Model(plates, prm)
        if hinted:
            m.allow = allow_from(m, hint)
            if not m.allow:
                return None
        g, sr = assemble(m, fixed={k: np.asarray(seeds[use[k]], float) @ m.to_member[k] for k in fix} or None)
        return m, g, sr
    best = None
    if hint and len(use) == len(parts):
        best = go(True)
        if best and (sum(len(s.pose) for s in best[1]) < hint.get("placed", 0) or sum(s.cost for s in best[1]) > hint.get("cost", 0.0) + 3.0):
            best = None
    hinted = best is not None
    m, groups, sr = best or go(False)
    groups = [s if fix else settle(m, s) for s in groups if len(s.pose) >= 2]
    whole = groups[:1]
    if strict and not fix:
        groups = sorted((q for s in groups for q in trim(m, s, strict)), key=lambda s: -len(s.pose))
    if not groups:
        return None
    poses, conf, gs, fits = {}, {}, [], []
    need = have = 0.0
    nopen = 0
    x = None
    labels = [q.label for q in plates]
    for s in groups:
        P = _stand(m, s, labels, fix)
        c = np.concatenate([M[:3] @ plates[i].corners for i, M in P.items()], axis=1)
        T = np.eye(4)
        if x is not None:                                      # 第二件起排在右边
            T[0, 3] = x - float(c[0].min())
            x += float(np.ptp(c[0])) + 30.0
        else:
            x = float(c[0].max()) + 30.0
        for i, M in P.items():
            poses[use[i]] = T @ M
            conf[use[i]] = float(s.conf[i])
        gs.append([use[i] for i in s.order])
        n0, h0 = need, have
        for (i, k), got in s.got.items():
            st = m.st[m.cls[i]][k]
            if st.partner and st.n >= 2:
                need += st.n
                have += min(st.n, got)
                nopen += got < 0.8 * st.n
        fits.append(round((have - h0) / (need - n0), 4) if need > n0 else 1.0)
    more = (alternatives(sr, groups[0], wide or 6, 7.0 if wide else 0.5) if groups[0] is whole[0] else [])
    alts = [{use[i]: M for i, M in _stand(m, s if fix else settle(m, s), labels, fix).items()} for s in more]
    return {"poses": poses, "groups": gs, "fits": fits, "conf": conf, "alts": alts, "alt_costs": [float(s.cost - groups[0].cost) for s in more], "explained": round(have / need, 4) if need else 1.0, "open": int(nopen),
            "links": sum(len(s.links) for s in groups), "pairs": joint_pairs(m, groups), "cost": float(sum(s.cost for s in groups)), "hinted": hinted,
            "jointed": sum(1 for c in m.cls if m.nr[c] > 0), "strips": [len(m.st[m.cls[i]]) for i in range(len(plates))] if len(use) == len(parts) else None}
