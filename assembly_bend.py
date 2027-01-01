"""弯板装配（D7，2027-01-01）：带活铰链的板怎么弯起来、套在哪块板的边上。

活铰链 = 一排密集的平行切缝。一块带活铰链的长条板，切缝之间的直段是硬的、切缝段是软的，软的地方弯成圆弧。
它总是贴着另一块板（端板）的边弯的：端板的轮廓是「直边 — 圆弧 — 直边 …」，硬段对直边、软段对圆弧。

做法（全是几何，不看是哪个生成器画的）：
  1. 找切缝 → 哪几段是软的（zones）；把板沿软段切开，硬段各当一块平板（rigid）；
  2. 端板轮廓上找圆弧 → 「直边 — 圆弧 — 直边」连成的路（guide）；
  3. 硬段上的卡榫和端板的卡榫能咬合 → 知道这一段贴在哪条直边、离边多远；从这里出发沿着路往两头走：
     软段的长度要和路上的圆弧长度差不多，走到圆弧尽头接下一个硬段（follow）；
  4. 每一种走法数一数全部硬段一共咬合了多少齿，最多的就是（wrap）；
  5. 端板和各个硬段的位置定了以后，剩下的平板交给 assembler.solve 接着拼（solve）。

软段和圆角之间不逐点检查穿透：位置是按圆弧算出来的。弯了以后的板用一串横截面表示（见 Bend）。
"""
from __future__ import annotations

import math

import numpy as np

import assembler as A

STEP = math.radians(7.5)               # 软段每转这么多度取一个横截面


# ------------------------------------------------------------------ 认切缝

def zones(part: dict, t: float):
    """板上的软段。返回 (轴向单位向量（垂直于切缝）, [(s0, s1)...] 沿轴向的范围, 切缝的间距（0 = 范围有准确记录）)；没有活铰链返回 None。

    只有切缝时，软段的头尾在第一条缝外面多远看不出来（一格到一格半），先取中间值，套到端板上以后再用卡榫校准（wraps）。"""
    ring = np.asarray(part["outer"], float)
    rec = [(np.asarray(j["a"], float), np.asarray(j["b"], float)) for j in part.get("joints") or [] if j.get("k") == "X"]
    if rec:                                                            # 生成器画的：范围有准确记录
        d = rec[0][1] - rec[0][0]
        ax = _positive(d / max(float(np.hypot(*d)), 1e-9))
        lo, hi = float((ring @ ax).min()), float((ring @ ax).max())
        out = sorted((max(lo, min(float(a @ ax), float(b @ ax))), min(hi, max(float(a @ ax), float(b @ ax)))) for a, b in rec
                     if abs(float((b - a) @ ax)) > 0.99 * float(np.hypot(*(b - a))))
        out = [(a, b) for a, b in out if b - a > 0.5]
        return (ax, out, 0.0) if out else None
    seg = []
    for l in part.get("lines") or []:
        for p, q in zip(l[:-1], l[1:]):
            d = (q[0] - p[0], q[1] - p[1])
            if math.hypot(*d) > max(2.0, 0.6 * t):
                seg.append(((p[0] + q[0]) / 2, (p[1] + q[1]) / 2, math.atan2(d[1], d[0]) % math.pi))
    for h in part.get("holes") or []:                                  # 切缝画成细长的孔
        r = np.asarray(h, float)
        if len(r) < 3:
            continue
        w = np.ptp(r, 0)
        if w.min() < 1.0 and w.max() > 6.0:
            c = r.mean(0)
            seg.append((float(c[0]), float(c[1]), 0.0 if w[0] > w[1] else math.pi / 2))
    if len(seg) < 5:
        return None
    S = np.array(seg)
    an = S[:, 2]
    near = lambda a: np.abs((an - a + math.pi / 2) % math.pi - math.pi / 2) < 0.02       # noqa: E731
    best = max(an, key=lambda a: near(a).sum())
    S = S[near(best)]
    if len(S) < 0.7 * len(seg):
        return None
    ax = _positive(np.array([math.sin(best), -math.cos(best)]))        # 垂直于切缝
    s = np.sort(S[:, :2] @ ax)
    s = s[np.r_[True, np.diff(s) > 0.05]]
    if len(s) < 3:
        return None
    gap = np.diff(s)
    g = float(np.median(gap))
    if g > 2.0 * t + 0.5:
        return None
    lo, hi = float((ring @ ax).min()), float((ring @ ax).max())
    out = []
    for r in np.split(s, np.flatnonzero(gap > max(2.2 * g, g + 0.8 * t)) + 1):
        if len(r) >= 3:
            out.append((max(float(r[0]) - 1.25 * g, lo), min(float(r[-1]) + 1.25 * g, hi)))
    return (ax, out, g) if out else None


def _positive(ax):
    """轴向取朝右的（竖着的取朝上的）。"""
    return -ax if ax[0] < -1e-9 or (abs(ax[0]) < 1e-9 and ax[1] < 0) else ax


def rigid(part: dict, ax, zs, t: float):
    """软段之间的硬段：[{"s": (s0, s1), "outer", "holes"}]，坐标还是这块板自己的坐标。软段一直到板头时，板头算一个零长度的硬段（outer = None）。"""
    from shapely.geometry import Polygon
    poly = Polygon(part["outer"], [h for h in part.get("holes") or [] if len(h) >= 3])
    if not poly.is_valid:
        poly = poly.buffer(0)
    nr = np.array([-ax[1], ax[0]])
    R = np.asarray(part["outer"], float)
    s, v = R @ ax, R @ nr
    lo, hi, v0, v1 = float(s.min()), float(s.max()), float(v.min()) - 1, float(v.max()) + 1
    edge = [lo] + [x for z in zs for x in z] + [hi]
    out = []
    for a, b in zip(edge[0::2], edge[1::2]):
        if b - a < 0.25:
            if a == lo or b == hi:
                out.append({"s": (a, b) if b - a > 0 else (a, a), "outer": None, "holes": []})
            continue
        for more in (0.0, 1.0):                                         # 板头上只剩几个榫头（连着它们的料在软段里）：往软段里多留 1 mm，别散成几块
            x0, x1 = (a - more if a > lo else a), (b + more if b < hi else b)
            q = poly.intersection(Polygon([tuple(ax * x + nr * y) for x, y in ((x0, v0), (x1, v0), (x1, v1), (x0, v1))]))
            ps = [g for g in getattr(q, "geoms", [q]) if g.geom_type == "Polygon" and g.area > 0.2 * t * t]
            if len(ps) == 1:
                break
        if not ps:
            out.append({"s": (a, b), "outer": None, "holes": []})
            continue
        g = max(ps, key=lambda g: g.area)
        out.append({"s": (a, b), "outer": [list(p) for p in g.exterior.coords[:-1]], "holes": [[list(p) for p in r.coords[:-1]] for r in g.interiors]})
    return out


# ------------------------------------------------------------------ 端板轮廓上的路

class Line:
    def __init__(self, p, d, n):
        self.p, self.d, self.len = np.asarray(p, float), np.asarray(d, float), float(n)
        self.turn = 0.0

    def at(self, u, off):
        return self.p + self.d * u + np.array([self.d[1], -self.d[0]]) * off, self.d

    def inner(self, off, t):
        return self.len


class Arc:
    """圆弧：圆心 c、半径 r、起始角 a0、转角 sw（+ = 逆时针 = 往左拐 = 端板在里面）。u = 弧长。"""

    def __init__(self, c, r, a0, sw):
        self.c, self.r, self.a0, self.sw = np.asarray(c, float), float(r), float(a0), float(sw)
        self.len = self.r * abs(self.sw)
        self.turn = self.sw

    def at(self, u, off):
        a = self.a0 + self.sw * (u / self.len)
        e = np.array([math.cos(a), math.sin(a)])
        s = 1.0 if self.sw > 0 else -1.0
        return self.c + e * (self.r + s * off), np.array([-e[1], e[0]]) * s

    def inner(self, off, t):
        """贴在离端板边 off 处（板厚中间）的板，弯得最紧的那一面有多长。"""
        return max(0.0, self.r + (off if self.sw > 0 else -off) - t / 2) * abs(self.sw)


def arcs(ring):
    """逆时针轮廓上的圆弧：(整理过的轮廓, [(Arc, 起点号, 终点号)...])，按绕行顺序。轮廓是折线，圆弧 = 一串朝同一边小角度拐弯的点。"""
    r = np.asarray(ring, float)
    keep = [0]                                                          # 挨得太近的点并成一个（零点零几毫米的碎段，方向全是舍入误差）；圆弧上的点不能再删，不然端点不准
    for k in range(1, len(r)):
        if np.hypot(*(r[k] - r[keep[-1]])) > 0.03:
            keep.append(k)
    if len(keep) > 1 and np.hypot(*(r[keep[-1]] - r[0])) <= 0.03:
        keep.pop()
    r = r[keep]
    if A.ring_area(r) < 0:
        r = r[::-1]
    n = len(r)
    d = np.roll(r, -1, 0) - r
    a = np.arctan2(d[:, 1], d[:, 0])
    tn = (a - np.roll(a, 1) + math.pi) % (2 * math.pi) - math.pi        # 每个点拐多少
    sm = (np.abs(tn) > math.radians(0.25)) & (np.abs(tn) < math.radians(34))
    if n < 4:
        return r, []
    ln = np.hypot(*d.T)
    k0 = (int(ln.argmax()) + 1) % n if sm.all() else int(np.flatnonzero(~sm)[0])      # 整圈没有尖角：从最长的直边后面数起
    out = []

    def fine(err, rad):
        return err <= 0.05 + 0.001 * rad

    def circle(P):
        """最合适的圆：(圆心, 半径, 最大偏差)。"""
        o = P.mean(0)
        sol = np.linalg.lstsq(np.c_[2 * (P - o), np.ones(len(P))], ((P - o) ** 2).sum(1), rcond=None)[0]
        rad = math.sqrt(max(sol[2] + sol[:2] @ sol[:2], 1e-9))
        return sol[:2] + o, rad, float(np.abs(np.hypot(*(P - o - sol[:2]).T) - rad).max())

    def one(idx):
        P, sw = r[idx], float(tn[idx].sum())
        if len(idx) < 3 or abs(sw) < math.radians(10):
            return
        c, rad, err = circle(P)
        if not fine(err, rad) and len(idx) >= 6:                        # 不是一个圆：两段圆弧之间的直边太短，没在直边处断开。找一个断点，两半各是一个圆
            k = min(range(3, len(idx) - 2), key=lambda k: max(circle(P[:k])[2], circle(P[k:])[2]))
            if all(fine(e, q) for _c, q, e in (circle(P[:k]), circle(P[k:]))):
                one(idx[:k])
                one(idx[k:])
                return
        if err > 0.15 + 0.01 * rad or rad > 5000:                       # 近似的圆（手画的曲线）凑合用，差得多的不算
            return
        i0, i1 = int(idx[0]), int(idx[-1])
        ch, bend = 1.7 * float(np.median(ln[idx[:-1]])), 0.75 * float(np.median(np.abs(tn[idx])))
        # 圆弧的头一个点正好是个尖角（接着就是榫头）：也在圆上，算进来。圆弧真到头时，最后一个点只拐半步
        if not sm[(i0 - 1) % n] and ln[(i0 - 1) % n] < ch and abs(tn[i0]) > bend and abs(np.hypot(*(r[(i0 - 1) % n] - c)) - rad) < 0.05:
            i0 = (i0 - 1) % n
        if not sm[(i1 + 1) % n] and ln[i1] < ch and abs(tn[i1]) > bend and abs(np.hypot(*(r[(i1 + 1) % n] - c)) - rad) < 0.05:
            i1 = (i1 + 1) % n
        a0, a1 = math.atan2(*(r[i0] - c)[::-1]), math.atan2(*(r[i1] - c)[::-1])
        w = (a1 - a0) % (2 * math.pi) - (2 * math.pi if sw < 0 else 0.0)
        out.append((Arc(c, rad, a0, w if abs(w - sw) < 0.5 else sw), i0, i1))

    k = 0
    while k < n:
        i = (k0 + k) % n
        if not sm[i]:
            k += 1
            continue
        m = k
        while m + 1 < n and sm[(k0 + m + 1) % n] and np.sign(tn[(k0 + m + 1) % n]) == np.sign(tn[i]):
            m += 1
        run = [(k0 + q) % n for q in range(k, m + 1)]
        L = ln[run[:-1]]                                                # 两段圆弧之间夹着一条没有卡榫的直边时，在直边处断开
        brk = np.flatnonzero(L > max(1.5, 2.5 * float(np.median(L)))) + 1 if len(L) else []
        for idx in np.split(np.array(run), brk):
            one(idx)
        k = m + 1
    return r, out


def guides(ring, t: float):
    """端板轮廓上弯板能走的路：[(元素列表, 是不是一整圈)]。两头是直边（到尖角为止），中间圆弧和直边相间。"""
    r, arc = arcs(ring)
    if not arc:
        return []
    n = len(arc)
    link = []                                                           # 第 k 段弧的终点怎么接到下一段弧的起点
    for k in range(n):
        (a, _i, e), (b, q, _j) = arc[k], arc[(k + 1) % n]
        d, d2 = a.at(a.len, 0)[1], b.at(0, 0)[1]
        D = r[q] - r[e]
        L = float(np.hypot(*D))
        ok = (n > 1 or L > 1) and d @ d2 > 0.999 and (L < 0.05 or (d @ D > 0 and abs(d[0] * D[1] - d[1] * D[0]) < 0.3))
        link.append(L if ok else None)

    def ray(i, d, step):
        """从第 i 个点顺着（step = 1）/ 逆着（-1）轮廓走，轮廓一直贴着方向 d 的这条线（离开不超过 1.3 个板厚：榫头）走到多远。"""
        p, far = r[i], 0.0
        for q in range(1, len(r)):
            v = r[(i + step * q) % len(r)] - p
            if abs(d[0] * v[1] - d[1] * v[0]) > 1.3 * t + 0.3 or v @ d < far - 1.3 * t:
                break
            far = max(far, float(v @ d))
        return far
    out = []
    if all(x is not None for x in link):
        el = []
        for k in range(n):
            el.append(arc[k][0])
            p, d = arc[k][0].at(arc[k][0].len, 0)
            el.append(Line(p, d, link[k]))
        return [(el, True)]
    k0 = next(k for k in range(n) if link[k - 1] is None)
    k = 0
    while k < n:
        i = (k0 + k) % n
        p, d = arc[i][0].at(0, 0)
        L = ray(arc[i][1], -d, -1)
        el = [Line(p - d * L, d, L)] if L > 0.3 else []
        while True:
            el.append(arc[i][0])
            p, d = arc[i][0].at(arc[i][0].len, 0)
            k += 1
            if link[i] is None:
                L = ray(arc[i][2], d, 1)
                if L > 0.3:
                    el.append(Line(p, d, L))
                break
            el.append(Line(p, d, link[i]))
            i = (i + 1) % n
        out.append((el, False))
    return out


def reverse(el):
    """同一条路反着走（偏移的正负也跟着反：右手边变成左手边）。"""
    out = []
    for e in reversed(el):
        if isinstance(e, Line):
            out.append(Line(e.p + e.d * e.len, -e.d, e.len))
        else:
            out.append(Arc(e.c, e.r, e.a0 + e.sw, -e.sw))
    return out


# ------------------------------------------------------------------ 沿着路把硬段一段段放下去

def _walk(el, k, u, L, off, t, R=1e9):
    """从第 k 个元素的 u 处往前走一段软板（弯得最紧的那一面长 L），到哪里能接一个长 R 的硬段：(元素号, u)；接不上返回 None。"""
    rem = 1.03 * L                                                      # 软段常常画得比圆弧短 5% 左右，装的时候绷紧
    tol = 0.12 * L + 1.0
    while k < len(el):
        e = el[k]
        w = e.inner(off, t)
        left = max(0.0, w * (1 - u / e.len)) if e.len > 1e-6 else 0.0
        if isinstance(e, Line):
            if rem <= left + 1e-6:
                return k, (0.0 if u == 0.0 and rem < tol else u + rem)
        elif rem < left:                                                # 停在圆弧中间：离哪头近就算到哪头
            if left - rem < tol and k + 1 < len(el) and isinstance(el[k + 1], Line):
                return k + 1, 0.0
            if left - rem < tol and k + 1 == len(el):
                return k + 1, 0.0                                       # 圆弧正好是路的尽头
            if R < 3 * t + 1:                                           # 很短的硬段（板头的接缝）可以停在圆弧中间
                f = u / e.len + rem / w
                return k, e.len * (0.5 if abs(f - 0.5) < 0.05 else f)
            return None
        rem -= left
        k, u = k + 1, 0.0
        if rem < tol and k < len(el) and isinstance(el[k], Line) and el[k].len > 0.3:
            return k, 0.0
    return (len(el), 0.0) if rem < tol else None


def _along(el, k, u, segs, flex, off, t):
    """第一个硬段的终点在第 k 条直边的 u 处，往前把后面的硬段都放下去。segs：后面各硬段的长度；flex：中间各软段的长度。
    返回每个硬段起点的 (元素号, u)，放不下去的从那里起都是 None。"""
    out = []
    for n, (L, R) in enumerate(zip(flex, segs)):
        got = _walk(el, k, u, L, off, t, R) if k is not None else None
        if got is not None and got[0] < len(el):
            e = el[got[0]]
            last = got[0] == len(el) - 1
            more = 1.5 + 1.6 * t * (n == len(segs) - 1)                 # 板头有接缝的榫头，会伸到下一段圆弧上
            if got[1] + R > e.len + more and not last and isinstance(e, Line):
                got = None                                              # 硬段比直边长，会拐到下一段圆弧上
        if got is None or got[0] >= len(el):
            k = None
            out.append(None)
            continue
        out.append(got)
        k, u = got[0], got[1] + R
    return out


def _between(path, a, b, off, t):
    """路上从 a 到 b（(元素号, u)），弯板弯得最紧的那一面有多长。"""
    L = 0.0
    for k in range(a[0], b[0] + 1):
        e = path[k]
        p, q = (a[1] if k == a[0] else 0.0), (b[1] if k == b[0] else e.len)
        if e.len > 1e-6:
            L += e.inner(off, t) * (q - p) / e.len
    return L


def _straight(path, a, b):
    """路上从 a 到 b，直边占多长。"""
    return sum(max(0.0, (b[1] if k == b[0] else path[k].len) - (a[1] if k == a[0] else 0.0)) for k in range(a[0], b[0] + 1) if isinstance(path[k], Line))


def _calibrate(w, path, spots, S, F, snap, i0, ax, t, gap):
    """只有切缝的图纸：软段的头尾估计得有零点几毫米出入。卡榫对准以后，圆弧从哪里开始是知道的，反推出软段真正的头尾，
    再按同样的出入挪没有卡榫的硬段（盖子）——软段里的切缝是居中画的，两头差得一样多；一样长的软段差得也一样多。"""
    n, e = len(S), {}
    for a in range(n):
        if snap[a] and isinstance(path[spots[a][0]], Line):
            L = path[spots[a][0]]
            at = (w.T[a] @ np.array([*(ax * S[a][0]), t / 2, 1.0]))[:2]
            u0 = float((at - L.p) @ L.d)                               # 硬段的头（按估计的范围）在这条直边上的位置
            for z, d in ((a - 1, u0), (a, L.len - u0 - (S[a][1] - S[a][0]))):
                if 0 <= z < n - 1 and abs(d) < 0.8 * gap:
                    e.setdefault(round(F[z]), d)
    for a in range(n):
        if w.T[a] is None or snap[a] or a == i0:
            continue
        z = a - 1 if a > i0 else a
        d = e.get(round(F[z]))
        if d is not None:
            w.T[a] = _place(path, spots[a], w.off, w.V, w.h, S[a][0] - d if a > i0 else S[a][0] + d, ax, t)


class Wrap:
    """一块弯板贴着端板的一种走法。"""
    __slots__ = ('score', 'T', 'spots', 'guide', 'flip', 'off', 'V', 'h', 'span', 'hit', 'path', 'closed', 'miss', 'z')


def _teeth(q, st, ax, M, t):
    """硬段 q 朝着端板的那条边上有几个台阶（卡带要落在端板的厚度里）。"""
    return sum(s.n for s in st if s.n >= 2 and abs(float(s.u @ ax)) > 0.999 and abs(float((M @ np.array([*s.o, q.t / 2, 1.0]))[2]) - t / 2) < 1.0)


def _place(el, spot, off, V, h, s0, ax, t):
    """硬段起点（沿轴向 s0）放在路上的 spot 处：弯板局部 → 端板局部 的 4×4。"""
    k, u = spot
    P, d = el[k].at(u, off)
    U = np.array([d[0], d[1], 0.0])
    W = np.cross(U, V)
    L = np.array([[ax[0], -ax[1], 0.0], [ax[1], ax[0], 0.0], [0.0, 0.0, 1.0]])      # 列：轴向、切缝方向、厚度方向
    R = np.stack([U, V, W], 1) @ L.T
    M = np.eye(4)
    M[:3, :3] = R
    M[:3, 3] = np.array([P[0], P[1], h]) - U * s0 - W * (t / 2)
    return M


def wraps(host: A.Plate, hst, gds, part, ax, rig, rp, rst, gap, t: float, limit=12):
    """弯板 part 贴着端板 host 的全部走法，咬合多的在前。

    gds：guides(host 轮廓)；rig：硬段；rp / rst：每个硬段当成平板的 Plate 和它的卡带；gap：切缝间距（见 zones）。"""
    n = len(rig)
    S = [q["s"] for q in rig]
    R = [b - a for a, b in S]
    F = [S[i + 1][0] - S[i][1] for i in range(n - 1)]
    nr = np.array([-ax[1], ax[0]])
    v = np.asarray(part["outer"], float) @ nr
    v0, v1 = float(v.min()), float(v.max())
    rel = []
    for i in range(n):
        st = rst[i]
        if not st or rp[i] is None:
            rel.append(np.zeros((0, 4, 4)))
            continue
        T, _m, _c, _a, j, an = A.relations(host, hst, rp[i], st, max_rel=3000)
        ok = ~an & (np.abs(T[:, 2, :2] @ ax) < 0.02) & np.array([abs(float(st[q].u @ ax)) > 0.999 for q in j], bool) if len(T) else np.zeros(0, bool)
        rel.append(T[ok] if len(T) else T)
    out, seen = [], set()
    for g, (el0, closed) in enumerate(gds):
        for flip in (False, True):
            el = reverse(el0) if flip else el0
            m = len(el)
            path = el * 3 if closed else el
            for i in range(n):
                for T0 in rel[i]:
                    U0 = T0[:3, :3] @ np.array([ax[0], ax[1], 0.0])
                    V = T0[:3, :3] @ np.array([nr[0], nr[1], 0.0])
                    P = (T0 @ np.array([*(ax * S[i][0]), t / 2, 1.0]))[:3]
                    for k in range(m):
                        e = el[k]
                        if not isinstance(e, Line) or e.d @ U0[:2] < 0.9999:
                            continue
                        v = P[:2] - e.p
                        u, off = float(v @ e.d), float(v @ np.array([e.d[1], -e.d[0]]))
                        sd = -off if flip else off                     # 端板外侧为正
                        ends = not closed and k in (0, m - 1)
                        if not -6 * t < sd < 2.5 * t or u < -1.5 - (1e3 if ends and k == 0 else 0) or u + R[i] > e.len + 1.5 + (1e3 if ends and k == m - 1 else 0):
                            continue
                        h = float(P[2])
                        key = (g, flip, i, k, round(u), round(off, 1), round(V[2]), round(h, 1))
                        if key in seen:
                            continue
                        seen.add(key)
                        kk = k + m if closed else k
                        spots = [None] * n
                        spots[i] = (kk, u)
                        for a, q in enumerate(_along(path, kk, u + R[i], R[i + 1:], F[i:], off, t)):
                            spots[i + 1 + a] = q
                        back = _along(reverse(path), len(path) - 1 - kk, path[kk].len - u, R[:i][::-1], F[:i][::-1], -off, t)
                        for a, q in enumerate(back):
                            if q is not None:                           # 反着走时的起点 = 正着看的终点
                                z = len(path) - 1 - q[0]
                                spots[i - 1 - a] = (z, path[z].len - q[1] - R[i - 1 - a])
                        w = Wrap()
                        w.guide, w.flip, w.off, w.V, w.h, w.spots, w.path, w.closed = g, flip, off, np.round(V, 6), h, spots, path, closed
                        w.T = [None if q is None else _place(path, q, off, w.V, h, S[a][0], ax, t) for a, q in enumerate(spots)]
                        w.score, w.hit, w.miss = 0.0, 0, sum(q is None for q in spots)
                        for a in range(n - 1):                          # 软段的长度和路上的长度越接近越好，而且应该正好盖住圆弧、不占直边（圆角盒的短边上，只有一个齿的板头放哪边都咬合）
                            if spots[a] is not None and spots[a + 1] is not None and F[a] > 0:
                                x, y = (spots[a][0], spots[a][1] + R[a]), spots[a + 1]
                                w.score -= 12.0 * max(0.0, abs(_between(path, x, y, off, t) / F[a] - 1.025) - 0.03) + 0.25 * _straight(path, x, y)
                        w.z = tuple(sorted((h + float(V[2]) * v0, h + float(V[2]) * v1)))      # 弯板在端板法线方向上占哪一段
                        snap = [False] * n
                        for a in range(n):
                            if w.T[a] is not None and len(rel[a]):      # 有卡榫的硬段：对准卡榫的准确位置
                                c = np.array([*(ax * (S[a][0] + S[a][1]) / 2 + nr * 0), t / 2, 1.0])
                                df = np.abs(rel[a] - w.T[a])[:, :3, :3].max((1, 2)) + np.linalg.norm((rel[a] @ c - w.T[a] @ c)[:, :3], axis=1) / 50
                                q = int(df.argmin())
                                if df[q] < 0.06:
                                    w.T[a], snap[a] = rel[a][q], True
                        if gap:
                            _calibrate(w, path, spots, S, F, snap, i, ax, t, gap)
                        for a in range(n):
                            if w.T[a] is None or rp[a] is None:
                                continue
                            pen, cnt, mis, _x, _y = A.pair_eval_many(host, np.eye(4), rp[a], w.T[a][None])
                            w.score += float(cnt[0]) - float(mis[0]) - 30.0 * (pen[0] > 0.9)
                            w.hit += int(cnt[0])
                            own = _teeth(rp[a], rst[a], ax, w.T[a], t)
                            w.score -= 0.25 * max(0.0, own - float(cnt[0]))
                            w.miss += int(own >= 4 and cnt[0] < 0.3 * own)      # 这一段朝着端板的边上有一排卡榫，却一个都没咬上：不该贴在这里
                        w.score -= 3.0 * w.miss
                        a, b = [x for x in range(n) if spots[x] is not None][0::max(1, sum(q is not None for q in spots) - 1)][:2] if sum(q is not None for q in spots) > 1 else (i, i)
                        pos = lambda q: sum(x.len for x in path[:q[0]]) + q[1]      # noqa: E731
                        w.span = (pos(spots[a]), pos(spots[b]) + R[b])
                        if flip:
                            tot = sum(x.len for x in path)
                            w.span = (tot - w.span[1], tot - w.span[0])
                        out.append(w)
    out.sort(key=lambda w: -w.score)
    keep = []
    for w in out:                                                       # 从不同硬段出发得到的同一种走法只留一个
        if not any(all((p is None) == (q is None) and (p is None or np.abs(p - q).max() < 0.5) for p, q in zip(w.T, k.T)) for k in keep):
            keep.append(w)
            if len(keep) >= limit:
                break
    return keep


# ------------------------------------------------------------------ 弯了以后的样子

def frames(w: Wrap, ax, rig, lo, hi, t: float):
    """弯板在各个横截面处的位置：(s 列表（递增）, 对应的「弯板局部 → 端板局部」4×4 列表)。
    硬段两端用同一个位置；软段沿路取一串横截面。没放下去的那一截不弯，顺着放下去的最后一段伸直。"""
    S = [q["s"] for q in rig]
    on = [i for i in range(len(rig)) if w.T[i] is not None]
    s, M = [], []
    a, b = on[0], on[-1]
    for i in range(a, b + 1):
        s += [S[i][0], S[i][1]]
        M += [w.T[i], w.T[i]]
        if i == b:
            break
        (k0, u0), (k1, u1) = w.spots[i], w.spots[i + 1]
        u0 += S[i][1] - S[i][0]
        L = S[i + 1][0] - S[i][1]
        # 路上从 (k0, u0) 到 (k1, u1)，弯板厚度中间那一面走多长
        seg = []                                                        # (元素, 起 u, 止 u, 中面长度)
        for k in range(k0, k1 + 1):
            e = w.path[k]
            p, q = (u0 if k == k0 else 0.0), (u1 if k == k1 else e.len)
            if isinstance(e, Arc):
                f = (e.r + (w.off if e.sw > 0 else -w.off)) / e.r
                n = max(2, int(math.ceil(abs(e.sw) * (q - p) / e.len / STEP)))
            else:
                f, n = 1.0, 1
            if q - p > 1e-6:
                seg += [(e, p + (q - p) * j / n, p + (q - p) * (j + 1) / n, f * (q - p) / n) for j in range(n)]
        tot = sum(x[3] for x in seg)
        if tot <= 1e-6:
            continue
        c0, c1 = np.array([*(ax * S[i][1]), t / 2, 1.0]), np.array([*(ax * S[i + 1][0]), t / 2, 1.0])
        e0 = (w.T[i] @ c0)[:3] - np.array([*w.path[k0].at(u0, w.off)[0], w.h])
        e1 = (w.T[i + 1] @ c1)[:3] - np.array([*w.path[k1].at(u1, w.off)[0], w.h])
        e0[2] = e1[2] = 0.0
        d = 0.0
        for e, _p, q, l in seg[:-1]:
            d += l
            f = d / tot
            x = S[i][1] + L * f
            k = next(k for k in range(k0, k1 + 1) if w.path[k] is e)
            F = _place(w.path, (k, q), w.off, w.V, w.h, x, ax, t)
            F[:3, 3] += (1 - f) * e0 + f * e1
            s.append(x)
            M.append(F)
    if s[0] > lo + 1e-6:
        s, M = [lo, *s], [M[0], *M]
    if s[-1] < hi - 1e-6:
        s, M = [*s, hi], [*M, M[-1]]
    return s, M


def choose(parts, flex, plates, t: float, limit=12):
    """弯板各贴在哪块端板的哪一段：[(端板下标, {弯板下标: Wrap})...]，咬合最多的那几种（一样多的都留着：绕半圈、正反套，光看端板分不出来），
    和 {弯板下标: (轴向, 硬段, 硬段当成的平板, 它们的卡带, 切缝间距)}。"""
    info = {}
    for i, z in flex.items():
        rig = rigid(parts[i], z[0], z[1], t)
        rp = [A.Plate(q["outer"], q["holes"], t) if q["outer"] else None for q in rig]
        info[i] = (z[0], rig, rp, [A.strips(q, t) if q else [] for q in rp], z[2])
    best = []
    for h, H in plates.items():
        gds = guides(parts[h]["outer"], t)
        hst = A.strips(H, t) if gds else []
        if not hst:
            continue
        every = {i: wraps(H, hst, gds, parts[i], *info[i], t, limit=120) for i in flex}
        every = {i: [w for w in ws if w.score > 0 and w.hit >= 4] or [w for w in ws if w.miss == 0 and w.hit >= 2 and w.score > -3]
                 for i, ws in every.items()}                            # 只有一个榫头的，要每一截都贴得上才算
        todo = sorted((i for i in flex if every[i]), key=lambda i: -every[i][0].score)
        if not todo:
            continue
        clash: dict[tuple, bool] = {}

        def fits(i, a, j, b):
            """第 i 块弯板的第 a 种走法，和第 j 块的第 b 种走法能不能同时用。"""
            w, v = every[i][a], every[j][b]
            if abs(w.z[0] - v.z[0]) + abs(w.z[1] - v.z[1]) > 1.0:      # 几块弯板首尾相接：上下要对齐
                return False
            if any(g == w.guide and min(y, w.span[1]) - max(x, w.span[0]) > 2.2 * t for g, x, y in _laps([(v.guide, *v.span)], w, gds)):
                return False
            k = (i, a, j, b)
            if k not in clash:
                clash[k] = _clash(info, i, w, j, v)
            return not clash[k]

        for a0, w0 in enumerate(every[todo[0]]):
            if w0.score < every[todo[0]][0].score - 1.5:
                break
            same = {i: sorted(range(len(every[i])), key=lambda a: (every[i][a].flip != w0.flip, abs(every[i][a].V[2] - w0.V[2]) > 0.1)) for i in todo}      # 一样的几块先按同一个方向套
            full: list = []                                             # 几块弯板一起找位置：放不下时退回去换前一块的走法
            left = [400]

            def go(k, got, tot):
                if not full or (len(got), tot) > full[0][:2]:
                    full[:] = [(len(got), tot, dict(got))]
                if k == len(todo) or left[0] <= 0:
                    return
                i = todo[k]
                for a in same[i]:
                    w = every[i][a]
                    left[0] -= 1
                    if all(fits(i, a, j, b) for j, b in got.items()):
                        got[i] = a
                        go(k + 1, got, tot + w.score)
                        del got[i]
                        if full[0][0] == len(todo) or left[0] <= 0:
                            return
                go(k + 1, got, tot)                                     # 这一块哪里都放不下：空着
            go(1, {todo[0]: a0}, w0.score)
            _n, tot, ix = full[0]
            got = {i: every[i][a] for i, a in ix.items()}
            best.append((sum(w.miss for w in got.values()) + 9 * (len(flex) - len(got)), -tot, h, got))
    # 弯板每一截都贴上了的优先（圆弧长度对得上，比多咬合几个齿更说明问题），再看咬合了多少。
    # 每块端板的头几名轮流排（盖子的侧边上也有圆角，光看它自己分不出弯板该套哪块），由后面接别的板的结果来定
    top = max((-b[1] for b in best), default=0.0)
    by: dict[int, list] = {}
    for b in sorted((b for b in best if -b[1] > 0.3 * top or top < 4), key=lambda b: b[:2]):
        q = by.setdefault(b[2], [])
        if not q or (b[0] == q[0][0] and b[1] < q[0][1] + 1.5):
            q.append(b)
    low = min((q[0][0] for q in by.values()), default=0)
    by = {h: q for h, q in by.items() if q[0][0] <= low + 1}
    out = [b for k in range(limit) for b in sorted((q[k] for q in by.values() if len(q) > k), key=lambda b: b[:2])]
    return [b[2:] for b in out][:limit], info


def _clash(info, i, w, j, v):
    """两块弯板的硬段叠在一起了（首尾的接缝是榫头互相咬着的，对得上时只差零点几毫米）：叠的面积超过「弯板的高 × 0.35 mm」。"""
    lim = math.sqrt(0.35 * (w.z[1] - w.z[0]))
    for p, M in zip(info[i][2], w.T):
        for q, N in zip(info[j][2], v.T):
            if p is not None and q is not None and M is not None and N is not None and abs(float(M[:3, 2] @ N[:3, 2])) > 0.999 and A.parallel_overlap(p, M, q, N) > lim:
                return True
    return False


def _laps(busy, w, gds):
    """已经占了的段；路是一整圈时，同一段在三圈里各有一份。"""
    el, closed = gds[w.guide]
    tot = sum(e.len for e in el)
    return [(g, a + k * tot, b + k * tot) for g, a, b in busy for k in ((-2, -1, 0, 1, 2) if closed and g == w.guide else (0,))]


def solve(parts: list[dict], t: float, strict: float = 0.0, wide: int = 0) -> dict | None:
    """有弯板的一套板：弯板先贴着端板弯好，再把剩下的平板接上去。

    返回值和 assembler.solve 一样，多一个 "bends"：{弯板下标: {"axis": [x, y], "s": [s0, s1, ...], "m": [4×4, ...]}}
    —— m[i] 是 s[i] 那个横截面上的「弯板局部 → 弯板自己的 pose」，中间线性过渡。没有弯板、或者没有能贴的端板时返回 None。"""
    flex, plates = {}, {}
    for i, p in enumerate(parts):
        if len(p.get("outer") or []) < 3:
            continue
        z = zones(p, t)
        if z:
            flex[i] = z
        else:
            q = A.Plate(p["outer"], p.get("holes"), t, i, p.get("label") or "")
            if q.gross > 1e-3 and len(q.V) >= 3:
                plates[i] = q
    if not flex or not plates:
        return None
    sel, info = choose(parts, flex, plates, t)
    idx = list(plates)

    def attach(h, got, budget):
        """端板和弯板的硬段定好位置，接上别的平板。返回 (几块板、没接上几条、接上的比例, 板件（平板 + 硬段）, 结果)。"""
        ext = [parts[i] for i in idx]
        seeds = {idx.index(h): np.eye(4)}
        for i, w in got.items():
            for a, M in enumerate(w.T):
                if M is not None and info[i][2][a] is not None:
                    seeds[len(ext)] = M
                    q = info[i][1][a]
                    ext.append({"outer": q["outer"], "holes": q["holes"], "label": "", "of": i})
        res = A.solve(ext, t, seeds=seeds, strict=strict, wide=wide, budget=budget)
        if res is None:
            return None
        res["open"] = max(0, res["open"] - _excused(ext, res["poses"], got, info, t)) if res["open"] else 0
        return (len(res["poses"]) - len(seeds), -res["open"], round(res["explained"], 3)), ext, res
    best = None
    for h, got in sel:                                                  # 先都快速试一遍；卡榫全接上了（没有空着的卡榫，别的板也接不上来）就不用再试别的套法
        r = attach(h, got, 12000.0)
        if r and (best is None or r[0] > best[0]):
            best = (r[0], h, got, r[1], r[2])
            if r[0][1] == 0 and r[0][2] > 0.9:
                break
    if best is None:
        return None
    if best[0][1] < 0 or best[0][2] <= 0.9:                             # 没有一种是全对上的：最好的那种再仔细拼一遍
        r = attach(best[1], best[2], None)
        if r and r[0] > best[0]:
            best = (r[0], best[1], best[2], r[1], r[2])
    _sc, h, got, ext, res = best
    ep = [A.Plate(p["outer"], p.get("holes"), t, i, p.get("label") or "") for i, p in enumerate(ext)]
    fr = {i: frames(w, info[i][0], info[i][1], *_range(parts[i], info[i][0]), t) for i, w in got.items()}
    up, lid = _which_up(got, info, ep[idx.index(h)], ep, res["poses"], len(idx), t)

    f = A._facing([ep[i] for i in res["poses"]], list(res["poses"].values()))
    mir = float((f * np.array([ep[i].gross for i in res["poses"]])).sum()) < 0      # 图纸面大多朝里：整件东西照镜子翻过来（几种拼法一起翻，弯法才是同一个）

    def finish(poses):
        """图纸面朝外、立正，换回原来的板号。"""
        P, U = dict(poses), up
        if mir:
            P = {i: A._mirror(M, t) for i, M in P.items()}
            U = [v * np.array([1.0, 1.0, -1.0]) for v in up]
        Q = A._upright(ep, P, [q.label for q in ep], up=U, mute=() if len(U) == 2 and abs(U[0][2]) > 0.9 else range(len(idx), len(ep)))
        k = next(iter(P))
        G = Q[k] @ np.linalg.inv(P[k])
        Z = _front(got, info, lid, lambda M: G @ (A._mirror(M, t) if mir else M), t)
        if Z is not None:                                               # 绕竖轴转一下，盖子从前面掀开；还是从原来的左前角摆起
            lo0 = np.min([(M[:3] @ ep[i].corners).min(1) for i, M in Q.items()], 0)
            lo1 = np.min([(Z[:3] @ M @ ep[i].corners).min(1) for i, M in Q.items()], 0)
            Z[:3, 3] = lo0 - lo1
            Q, G = {i: Z @ M for i, M in Q.items()}, Z @ G
        out, bends = {idx[i]: M for i, M in Q.items() if i < len(idx)}, {}
        for i, (s, Ms) in fr.items():
            W = [G @ (A._mirror(M, t) if mir else M) for M in Ms]
            a = max((a for a, M in enumerate(got[i].T) if M is not None and info[i][2][a]), key=lambda a: info[i][2][a].gross)
            k = next(k for k in range(len(s) - 1) if s[k] >= info[i][1][a]["s"][0] - 1e-6)
            out[i] = W[k]
            inv = np.linalg.inv(W[k])
            bends[i] = {"axis": [float(x) for x in info[i][0]], "s": [float(x) for x in s], "m": [inv @ M for M in W]}
        return out, bends
    poses, bends = finish(res["poses"])
    alts, costs = [], []
    for a, c in zip(res["alts"], res["alt_costs"]):
        q = finish(a)[0]
        if all(any(i not in z or np.abs(q[i] - z[i]).max() > 0.05 for i in q) for z in [poses, *alts]):      # 摆出来一模一样的不算另一种
            alts.append(q)
            costs.append(c)
    groups = [sorted({idx[i] if i < len(idx) else ext[i]["of"] for i in g}) for g in res["groups"]]
    return {**res, "poses": poses, "alts": alts, "alt_costs": costs, "bends": bends, "groups": groups, "host": h, "pairs": set(), "strips": None}


def _excused(ext, poses, got, info, t):
    """没接全的卡带里，有几条不用算：没接上的台阶都挨着盖子（锁扣不是卡榫）或者弯板首尾的接缝。"""
    from shapely import points, distance
    P = {i: A.Plate(ext[i]["outer"], ext[i].get("holes"), t, i) for i in poses}
    box = []
    for i, w in got.items():
        ax, rig, rp, rst, _g = info[i]
        on = [a for a, M in enumerate(w.T) if M is not None]
        for a in on:
            if rp[a] is not None and not any(s.n >= 2 and abs(float(s.u @ ax)) > 0.999 for s in rst[a]):
                box.append((w.T[a][:3] @ rp[a].corners))
        v = np.array([[-ax[1], ax[0]]])
        ends = np.concatenate([rp[a].V for a in on if rp[a] is not None]) @ v.T
        for a in on:                                                    # 每个硬段的两头：板头的接缝、软硬交界（圆角插孔的一头挨着软段，硬段上没有对应的台阶）
            for x in rig[a]["s"]:
                box.append(w.T[a][:3] @ np.array([[*(ax * x + v[0] * float(y)), z, 1.0] for y in (ends.min(), ends.max()) for z in (0.0, t)]).T)
    box = [(b.min(1) - 1.4 * t, b.max(1) + 1.4 * t) for b in box]
    n = 0
    for i, p in P.items():
        if ext[i].get("of") is not None:
            continue
        for st in A.strips(p, t):
            if st.n < 2:
                continue
            q = np.array([*(st.o[:, None] + st.u[:, None] * st.s), np.full(st.n, t / 2), np.ones(st.n)])
            w = (poses[i] @ q)[:3].T
            hit = np.zeros(st.n, bool)
            for j, o in P.items():
                if j != i:
                    c = (A.inv_rigid(poses[j]) @ np.c_[w, np.ones(st.n)].T)[:3]
                    k = (c[2] > -0.4) & (c[2] < t + 0.4) & ~hit
                    if k.any():
                        hit[k] = distance(o.poly.boundary, points(c[0][k], c[1][k])) < 0.4
            if hit.any() and hit.sum() < 0.8 * st.n and ((st.n >= 4 and hit.sum() == st.n - 1)
                                                        or all(any((a < x).all() and (x < b).all() for a, b in box) for x in w[~hit])):
                n += 1
    return n


def _which_up(got, info, H, ep, poses, n, t):
    """弯好以后哪边朝上（端板坐标里的方向，可能有几个候选），和盖子是哪几个硬段 {弯板: [硬段号]}。

    没有卡榫连着端板的硬段是能掀开的盖子：朝上。没有盖子、弯板绕了一整圈（圆角盒、心形盒）：像罐头一样立着，
    没封口或者开口大的那头朝上。没绕满一圈的（U 形盒、鞋盒）：端板立着，哪边朝上看图纸（_upright）。"""
    lid, turn, free = np.zeros(3), 0.0, {}
    for i, w in got.items():
        ax, _rig, rp, rst, _g = info[i]
        for a, M in enumerate(w.T):
            if M is None or rp[a] is None:
                continue
            side = _teeth(rp[a], rst[a], ax, M, t)
            if side < 2 or A.pair_eval_many(H, np.eye(4), rp[a], M[None])[1][0] < 0.5 * side:
                k, u = w.spots[a]
                d = w.path[k].at(u, w.off)[1]
                lid += rp[a].gross * np.array([d[1], -d[0], 0.0]) * (-1.0 if w.flip else 1.0)      # 离开端板的方向
                free.setdefault(i, []).append(a)
        on = [q for q in w.spots if q is not None]
        turn += sum(e.sw for e in w.path[on[0][0]:on[-1][0] + 1] if isinstance(e, Arc))
    whole = sum(q.gross for i in got for q in info[i][2] if q)
    if np.abs(lid).max() > 0.12 * whole:
        return [np.eye(3)[k] * np.sign(lid[k]) for k in [int(np.abs(lid).argmax())]], free
    if abs(turn) > math.radians(265):
        z = np.array([0.0, 0.0, 1.0])
        lay = [i for i in poses if i < n and abs(poses[i][2, 2]) > 0.99]
        top = {1: 0.0, -1: 0.0}                                         # 两头各封住了多少
        zs = np.concatenate([(M @ ep[i].corners)[2] for i, M in poses.items()])
        for i in lay:
            zc = float((poses[i] @ ep[i].cen)[2])
            for g in (1, -1):
                if abs(zc - (zs.max() if g > 0 else zs.min())) < 0.2 * np.ptp(zs):
                    top[g] += ep[i].area
        if abs(top[1] - top[-1]) > 0.05 * max(top.values()):
            return [z if top[1] < top[-1] else -z], {}
        return [z, -z], {}
    return [np.array(v, float) for v in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0))], {}


def _front(got, info, lid, world, t):
    """绕竖轴该转多少，让盖子从前面掀开、铰链在后面（世界坐标 y 朝后）。返回 4×4；不用转返回 None。

    盖子 = 没有卡榫连着端板的硬段，掀开的那头 = 弯板的头；没有这样的段时，看有没有一处活铰链正好连着竖板和顶面（连盖盒）。"""
    way = np.zeros(3)
    for i, w in got.items():
        ax, rig, rp, _rst, _g = info[i]
        F = {a: world(M) for a, M in enumerate(w.T) if M is not None}
        at = lambda a, x: (F[a] @ np.array([*(ax * x), t / 2, 1.0]))[:3]      # noqa: E731
        on = sorted(F)
        for a in lid.get(i, []):
            e = a == on[0]
            if a in (on[0], on[-1]):                                    # 弯板的头：从铰链那边指向掀开的那头（锁扣那一截竖着时，用它外面的朝向）
                b = on[1] if e and len(on) > 1 else on[-2] if len(on) > 1 else a
                way += at(a, rig[a]["s"][0 if e else 1]) - at(b, rig[b]["s"][0 if e else 1])
        if not lid:
            hinge = [(a, b) for a, b in zip(on, on[1:]) if rp[a] is not None and rp[b] is not None]
            for a, b in hinge:
                flat = [c for c in (a, b) if abs(F[c][2, 2]) > 0.95]
                wall = [c for c in (a, b) if abs(F[c][2, 2]) < 0.1]
                if len(flat) == len(wall) == 1:
                    mid = lambda c: (F[c] @ rp[c].cen)[:3]              # noqa: E731
                    if mid(flat[0])[2] > mid(wall[0])[2]:
                        way += mid(flat[0]) - mid(wall[0])
    way[2] = 0.0
    if np.linalg.norm(way) < 2 * t:
        return None
    k = int(np.abs(way[:2]).argmax())
    c, s = {(0, 1): (0.0, -1.0), (0, -1): (0.0, 1.0), (1, 1): (-1.0, 0.0), (1, -1): (1.0, 0.0)}[(k, int(np.sign(way[k])))]      # 转到 −y
    if c == 1.0:
        return None
    Z = np.eye(4)
    Z[:2, :2] = [[c, -s], [s, c]]
    return Z


def _range(part, ax):
    s = np.asarray(part["outer"], float) @ ax
    return float(s.min()), float(s.max())


def pieces(part: dict, pose, bend, t: float):
    """弯好的板切成一小片一小片的平板（画图、查穿透用）：[(轮廓, 孔, 4×4, 是不是硬段)]。"""
    from shapely.geometry import Polygon
    ax = np.asarray(bend["axis"], float)
    nr = np.array([-ax[1], ax[0]])
    poly = Polygon(part["outer"], [h for h in part.get("holes") or [] if len(h) >= 3])
    if not poly.is_valid:
        poly = poly.buffer(0)
    v = np.asarray(part["outer"], float) @ nr
    v0, v1 = float(v.min()) - 1, float(v.max()) + 1
    out = []
    for k in range(len(bend["s"]) - 1):
        a, b = bend["s"][k], bend["s"][k + 1]
        if b - a < 1e-3:
            continue
        q = poly.intersection(Polygon([tuple(ax * x + nr * y) for x, y in ((a, v0), (b, v0), (b, v1), (a, v1))]))
        M0, M1 = np.asarray(bend["m"][k]), np.asarray(bend["m"][k + 1])
        hard = np.abs(M0 - M1).max() < 1e-6
        if not hard:                                                    # 一小段圆弧当成一块小平板：两头的位置连直线
            c0, c1 = (M0 @ np.array([*(ax * a), t / 2, 1.0]))[:3], (M1 @ np.array([*(ax * b), t / 2, 1.0]))[:3]
            V = M0[:3, :3] @ np.array([*nr, 0.0])
            U = (c1 - c0) / max(np.linalg.norm(c1 - c0), 1e-9)
            L = np.array([[ax[0], nr[0], 0.0], [ax[1], nr[1], 0.0], [0.0, 0.0, 1.0]])
            M0 = np.eye(4)
            M0[:3, :3] = np.stack([U, V, np.cross(U, V)], 1) @ L.T
            M0[:3, 3] = (c0 + c1) / 2 - M0[:3, :3] @ np.array([*(ax * (a + b) / 2), t / 2])
        for g in getattr(q, "geoms", [q]):
            if g.geom_type == "Polygon" and g.area > 1e-3:
                out.append(([list(p) for p in g.exterior.coords[:-1]], [[list(p) for p in r.coords[:-1]] for r in g.interiors], np.asarray(pose) @ M0, hard))
    return out
