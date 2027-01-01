"""出题机：先在 3D 里搭一个结构，再拆成平板（自动生成指接 / 榫头插孔 / 半槽十字），打乱顺序、随机转向、随机翻面。
标准答案 = 每块板原来的位置，所以能判断算法是不是「拼对了」，而不只是「能咬合」。
"""
from __future__ import annotations

import math
import random

import numpy as np
from shapely import affinity
from shapely.geometry import Polygon, box as sbox, Point
from shapely.ops import unary_union


class Slab:
    """轴对齐的板：法线轴 n，位置 [p, p+t]，另外两轴的范围。"""

    def __init__(self, n, p, lo, hi, t, tag=''):
        self.n, self.p, self.t, self.tag = n, p, t, tag
        self.ax = [a for a in range(3) if a != n]
        self.lo, self.hi = dict(zip(self.ax, lo)), dict(zip(self.ax, hi))
        self.cut = []
        self.pri = 0.0

    def rng(self, a):
        return (self.p, self.p + self.t) if a == self.n else (self.lo[a], self.hi[a])


def _sub(iv, lo, hi):
    """区间表减去 [lo, hi]。"""
    out = []
    for a, b in iv:
        if hi <= a + 1e-9 or lo >= b - 1e-9:
            out.append((a, b))
            continue
        if lo > a + 1e-9:
            out.append((a, lo))
        if hi < b - 1e-9:
            out.append((hi, b))
    return out


def carve(slabs, rng, play=0.0, boxes=False):
    """给每一对垂直相交的板开卡榫。返回连接数。"""
    for s in slabs:
        s.pri = rng.random()
    joints = 0
    for i, A in enumerate(slabs):
        for B in slabs[i + 1:]:
            if A.n == B.n:
                continue
            s_ax = 3 - A.n - B.n
            # A 的板面内有轴 B.n 和 s_ax；B 的板面内有轴 A.n 和 s_ax
            a0, a1 = A.lo[B.n], A.hi[B.n]
            b0, b1 = B.lo[A.n], B.hi[A.n]
            if a1 <= B.p + 1e-6 or a0 >= B.p + B.t - 1e-6 or b1 <= A.p + 1e-6 or b0 >= A.p + A.t - 1e-6:
                continue
            s0, s1 = max(A.lo[s_ax], B.lo[s_ax]), min(A.hi[s_ax], B.hi[s_ax])
            if s1 - s0 < 1e-6:
                continue
            joints += 1
            sq = {A.n: (A.p, A.p + A.t), B.n: (B.p, B.p + B.t)}
            free = [(s0, s1)]
            # 三块板相交的小方块归优先级最高的那块
            for C in slabs:
                if C is A or C is B or C.n != s_ax:
                    continue
                if C.p >= s1 - 1e-6 or C.p + C.t <= s0 + 1e-6:
                    continue
                if all(C.lo[ax] <= r[0] + 1e-6 and C.hi[ax] >= r[1] - 1e-6 for ax, r in sq.items()):
                    c0, c1 = max(s0, C.p), min(s1, C.p + C.t)
                    free = _sub(free, c0, c1)
                    win = max((A, B, C), key=lambda q: q.pri)
                    for q, o in ((A, B), (B, A)):
                        if q is not win:
                            q.cut.append((s_ax, c0, c1, o.n, o.p, o.p + o.t))
            thruA = a0 < B.p - 1e-6 and a1 > B.p + B.t + 1e-6
            thruB = b0 < A.p - 1e-6 and b1 > A.p + A.t + 1e-6
            for f0, f1 in free:
                L = f1 - f0
                if thruA and thruB:
                    # 半槽十字：槽必须开到板边，实物才插得进去；做不到就让一块整个穿过另一块的长孔
                    m = (f0 + f1) / 2 if rng.random() < 0.8 else f0 + L * rng.uniform(0.35, 0.65)
                    e = 1e-6
                    opt = []
                    if A.lo[s_ax] >= f0 - e and B.hi[s_ax] <= f1 + e:
                        opt.append([(f0, m, 'B'), (m, f1, 'A')])
                    if B.lo[s_ax] >= f0 - e and A.hi[s_ax] <= f1 + e:
                        opt.append([(f0, m, 'A'), (m, f1, 'B')])
                    if opt:
                        segs = rng.choice(opt)
                    else:
                        la, lb = A.hi[s_ax] - A.lo[s_ax], B.hi[s_ax] - B.lo[s_ax]
                        segs = [(f0, f1, 'A' if la < lb else 'B')]
                else:
                    segs = _fingers(f0, f1, A.t, rng, tee=thruA or thruB, male='A' if thruB else 'B' if thruA else None, boxes=boxes)
                for lo, hi, owner in segs:
                    lose, keep = (B, A) if owner == 'A' else (A, B)
                    e0 = play / 2 if lo > f0 + 1e-6 else 0.0
                    e1 = play / 2 if hi < f1 - 1e-6 else 0.0
                    lose.cut.append((s_ax, lo - e0, hi + e1, keep.n, keep.p, keep.p + keep.t))
    return joints


def _boxes_fingers(f0, f1, t, rng, male, other):
    """Boxes.py 的排法（edges.FingerJointBase.calcFingers）：榫头宽、间隔都是板厚的倍数，两端留空归另一块。"""
    L = f1 - f0
    finger, space = rng.choice([(2, 2), (2, 2), (2, 2), (3, 3), (1.5, 1.5), (2, 3)])
    finger, space, sur = finger * t, space * t, rng.choice([2.0, 2.0, 1.0, 3.0])
    n = int((L - (sur - 1) * space) // (space + finger))
    if n <= 0 and L > finger + t:
        n = 1
    if n <= 0:
        if L > 0.75 * t:
            return [(f0, f0 + L / 4, other), (f0 + L / 4, f0 + 3 * L / 4, male), (f0 + 3 * L / 4, f1, other)]
        return [(f0, f1, other)]
    left = L - n * (space + finger) + space
    out, x = [], f0
    a = f0 + left / 2
    for k in range(n):
        out.append((x, a, other))
        out.append((a, a + finger, male))
        x = a + finger
        a = x + space
    out.append((x, f1, other))
    return [o for o in out if o[1] - o[0] > 1e-6]


def _fingers(f0, f1, t, rng, tee, male, boxes=False):
    """把 [f0, f1] 分成交替归 A / B 的段。T 型时 male 的榫头之间留空（另一块保持整块）。"""
    L = f1 - f0
    other = 'B' if male == 'A' else 'A'
    if boxes:
        if not tee:
            male = rng.choice('AB')
            other = 'B' if male == 'A' else 'A'
        return _boxes_fingers(f0, f1, t, rng, male, other)
    if L < 1.2 * t:
        return [(f0, f1, rng.choice('AB') if not tee else other)]
    w = rng.uniform(1.6, 4.5) * t
    if tee:
        n = max(1, int(round(L / (2.2 * w))))
        if L < 3 * t:
            n = 1
        pitch = L / n
        tw = min(w, pitch * 0.55)
        out, x = [], f0
        for k in range(n):
            c = f0 + pitch * (k + 0.5)
            out.append((x, c - tw / 2, other))
            out.append((c - tw / 2, c + tw / 2, male))
            x = c + tw / 2
        out.append((x, f1, other))
        return [o for o in out if o[1] - o[0] > 1e-6]
    n = max(2, int(round(L / w)))
    if rng.random() < 0.75 and n % 2 == 0:
        n += 1                                         # 大多数软件用奇数段（两端对称）
    first = rng.choice('AB')
    sec = 'B' if first == 'A' else 'A'
    ws = L / n
    return [(f0 + k * ws, f0 + (k + 1) * ws, first if k % 2 == 0 else sec) for k in range(n)]


def outline(s: Slab, kerf=0.0, windows=()):
    a, b = s.ax
    p = sbox(s.lo[a], s.lo[b], s.hi[a], s.hi[b])
    cuts = []
    for s_ax, c0, c1, n2, p0, p1 in s.cut:
        r = {s_ax: (c0, c1), n2: (p0, p1)}
        cuts.append(sbox(r[a][0], r[b][0], r[a][1], r[b][1]))
    cuts += list(windows)
    if cuts:
        p = p.difference(unary_union(cuts))
    p = p.buffer(0)
    if p.geom_type != 'Polygon':
        # 三块板相交处孤立的小方块：实际设计里就是空着（盒子外角缺一小块）
        g = sorted(p.geoms, key=lambda q: -q.area)
        if any(q.area > 1.6 * s.t * s.t for q in g[1:]):
            return None
        p = g[0]
    if kerf:
        p = p.buffer(kerf / 2, join_style=2)
    return p


def _pose(s: Slab):
    """板局部 (x, y, z) → 世界：x 沿 ax[0]，y 沿 ax[1]，z 沿法线（保证右手系，必要时 z 反向）。"""
    M = np.zeros((4, 4))
    M[3, 3] = 1
    a, b = s.ax
    M[a, 0] = 1
    M[b, 1] = 1
    x, y = np.eye(3)[a], np.eye(3)[b]
    z = np.cross(x, y)
    M[:3, 2] = z
    M[s.n, 3] = s.p if z[s.n] > 0 else s.p + s.t
    return M


# ------------------------------------------------------------------ 各种结构

def design(rng: random.Random):
    """随机搭一个结构：返回 (板表, 说明)。"""
    t = rng.choice([2.0, 3.0, 3.0, 3.0, 4.0, 5.0, 6.0])
    kind = rng.choice(['box', 'box', 'box', 'tray', 'tray', 'shelf', 'shelf', 'table', 'steps', 'grid', 'nest', 'twobox', 'drawer'])
    R = lambda lo, hi: round(rng.uniform(lo, hi), 1)
    S: list[Slab] = []

    def slab(n, p, lo, hi, tag=''):
        S.append(Slab(n, p, lo, hi, t, tag))
        S[-1].comp = comp[0]

    comp = [0]
    X, Y, H = R(40, 220), R(40, 180), R(30, 160)
    if rng.random() < 0.2:
        Y = X
    if rng.random() < 0.18:
        H = X = Y
    if kind in ('box', 'tray', 'nest'):
        z0 = 0.0 if rng.random() < 0.6 else R(1.5 * t, 4 * t)         # 底板抬高：墙往下伸（T 型）
        slab(2, z0, (0, 0), (X, Y), 'bottom')
        slab(1, 0, (0, 0), (X, H), 'front')
        slab(1, Y - t, (0, 0), (X, H), 'back')
        slab(0, 0, (0, 0), (Y, H), 'left')
        slab(0, X - t, (0, 0), (Y, H), 'right')
        if kind == 'box' and rng.random() < 0.7:
            slab(2, H - t, (0, 0), (X, Y), 'top')
        if kind in ('tray', 'nest') or rng.random() < 0.3:
            hh = H if rng.random() < 0.5 else R(0.5 * H, H)
            if kind == 'box' and len(S) == 6:
                hh = H
            nx, ny = rng.choice([(1, 0), (2, 0), (1, 1), (2, 1), (0, 1), (3, 0), (2, 2)])
            xs = sorted(R(4 * t, X - 5 * t) for _ in range(nx)) if rng.random() < 0.4 else [round(X * (k + 1) / (nx + 1) - t / 2, 2) for k in range(nx)]
            ys = sorted(R(4 * t, Y - 5 * t) for _ in range(ny)) if rng.random() < 0.4 else [round(Y * (k + 1) / (ny + 1) - t / 2, 2) for k in range(ny)]
            last = -1e9
            for x in xs:
                if x - last > 4 * t and x > 2.5 * t and x < X - 3.5 * t:
                    slab(0, x, (0, z0), (Y, hh), 'div-x')
                    last = x
            last = -1e9
            for y in ys:
                if y - last > 4 * t and y > 2.5 * t and y < Y - 3.5 * t:
                    slab(1, y, (0, z0), (X, hh), 'div-y')
                    last = y
        if kind == 'nest':                                            # 盒子里再隔出一个小间
            x0 = R(0.3 * X, 0.6 * X)
            if x0 > 5 * t and X - x0 > 6 * t and not any(s.tag == 'div-y' for s in S):
                y0 = R(0.3 * Y, 0.6 * Y)
                if 4 * t < y0 < Y - 5 * t and all(abs(s.p - x0) > 4 * t for s in S if s.n == 0):
                    slab(0, x0, (0, z0), (Y, H), 'div-x')
                    nxt = min([s.p for s in S if s.n == 0 and s.p > x0 + 1] + [X - t])
                    slab(1, y0, (x0, z0), (nxt + t, H), 'cell')
    elif kind in ('twobox', 'drawer'):
        # 两个互不相连的盒子：大小只差一点（盒身 + 盒盖）或者外壳 + 抽屉
        H = max(H, 12 * t)
        X, Y = max(X, 16 * t), max(Y, 14 * t)

        def tray(x0, X, Y, H, open_front=False, top=False):
            slab(2, 0, (x0, 0), (x0 + X, Y), 'bottom')
            if not open_front:
                slab(1, 0, (x0, 0), (x0 + X, H), 'front')
            slab(1, Y - t, (x0, 0), (x0 + X, H), 'back')
            slab(0, x0, (0, 0), (Y, H), 'left')
            slab(0, x0 + X - t, (0, 0), (Y, H), 'right')
            if top:
                slab(2, H - t, (x0, 0), (x0 + X, Y), 'top')
        gap = rng.choice([0.2, 0.3, 0.5, 1.0])
        tray(0, X, Y, H, open_front=kind == 'drawer', top=kind == 'drawer')
        comp[0] = 1
        h2 = round(H * rng.uniform(0.3, 1.0), 1) if kind == 'twobox' else round(H - 2 * t - gap, 2)
        tray(X + 500, round(X - 2 * t - gap, 2), round(Y - (2 * t + gap if kind == 'twobox' else t + gap), 2), max(h2, 5 * t))
    elif kind == 'shelf':
        slab(0, 0, (0, 0), (Y, H), 'left')
        slab(0, X - t, (0, 0), (Y, H), 'right')
        n = rng.randint(2, 4)
        for k in range(n):
            z = (H - t) * k / max(1, n - 1)
            if 0 < k < n - 1 and rng.random() < 0.5:
                z += rng.uniform(-0.1, 0.1) * H
            o = rng.choice([0, 0, 2 * t])                             # 层板伸出侧板外
            slab(2, round(z, 2), (-o, 0), (X + o, Y), 'shelf')
        if rng.random() < 0.7:
            slab(1, Y - t, (0, 0), (X, H), 'back')
        if rng.random() < 0.3:
            x = R(0.3 * X, 0.7 * X)
            if x > 4 * t and x < X - 5 * t:
                slab(0, x, (0, 0), (Y, H), 'mid')
    elif kind == 'table':
        o = R(2 * t, 6 * t)
        slab(2, H - t, (0, 0), (X + 2 * o, Y + 2 * o), 'top')
        slab(0, o, (o, 0), (Y + o, H), 'leg1')
        slab(0, X + o - t, (o, 0), (Y + o, H), 'leg2')
        slab(1, round(o + Y * rng.uniform(0.3, 0.7), 1), (o - 2 * t, R(0.2 * H, 0.4 * H)), (X + o + 2 * t, H), 'beam')
    elif kind == 'steps':
        n = rng.randint(2, 3)
        w, d = X / n, H / n
        slab(1, 0, (0, 0), (X, H), 'side1')
        slab(1, Y - t, (0, 0), (X, H), 'side2')
        slab(2, 0, (0, 0), (X, Y), 'base')
        slab(0, X - t, (0, 0), (Y, H), 'back')
        for k in range(1, n + 1):
            slab(2, round(d * k - t, 2), (round(w * (k - 1), 2), 0), (X if k == n and False else round(w * k + (t if k < n else 0), 2), Y), 'tread')
            slab(0, round(w * (k - 1), 2), (0, round(d * (k - 1) - (t if k > 1 else 0), 2)), (Y, round(d * k, 2)), 'riser')
    elif kind == 'grid':
        nx, ny = rng.randint(2, 4), rng.randint(2, 4)
        for k in range(nx):
            slab(0, round((X - t) * (k + 0.5) / nx, 2), (0, 0), (Y, H), 'rib-x')
        for k in range(ny):
            slab(1, round((Y - t) * (k + 0.5) / ny, 2), (0, 0), (X, H), 'rib-y')
        if rng.random() < 0.6:
            slab(2, 0, (-t, -t), (X + t, Y + t), 'base')
    return S, t, kind


def make(seed: int, play=None, kerf=None, deco=True, flip=True, any_angle=True):
    """一道题：{'t', 'kind', 'parts': [{'outer','holes'}], 'truth': [4×4（这块板局部 → 世界）]}；不合理的结构返回 None。"""
    if seed // 100000 in (2, 7):                                      # 200000 ~ 299999、700000 ~ 799999：切片插接题
        return slices(seed)
    rng = random.Random(seed)
    S, t, kind = design(rng)
    if play is None:
        play = rng.choice([0.0, 0.0, 0.1, 0.2])
    if kerf is None:
        kerf = rng.choice([0.0, 0.0, 0.0, 0.1, 0.2])
    boxes = rng.random() < 0.5                                       # 一半按 Boxes.py 的排法，一半按别的软件常见的排法
    if boxes:
        rng_b = random.Random(seed * 7 + 1)
        st = rng_b.choice([1, 1, 2])
    carve(S, rng, play, boxes)
    out = []
    for s in S:
        win = []
        if deco and rng.random() < 0.3:
            a, b = s.ax
            w, h = s.hi[a] - s.lo[a], s.hi[b] - s.lo[b]
            m = 3.2 * t
            if w > 2 * m + 8 and h > 2 * m + 8:
                cx, cy = s.lo[a] + rng.uniform(m + 4, w - m - 4), s.lo[b] + rng.uniform(m + 4, h - m - 4)
                r = min(cx - s.lo[a] - m, s.hi[a] - m - cx, cy - s.lo[b] - m, s.hi[b] - m - cy, 25)
                if r > 2:
                    g = Point(cx, cy).buffer(r, 12) if rng.random() < 0.6 else sbox(cx - r, cy - r * 0.6, cx + r, cy + r * 0.6)
                    # 不要切到卡榫
                    strip = [sbox(*(lambda q: (q[a][0], q[b][0], q[a][1], q[b][1]))({c[0]: (c[1], c[2]), c[3]: (c[4], c[5])})) for c in s.cut]
                    if not strip or g.buffer(1.2 * t).disjoint(unary_union(strip)):
                        win.append(g)
        p = outline(s, kerf, win)
        if p is None or p.area < 4 * t * t:
            return None
        bare = outline(s, kerf, [])
        out.append((s, p, bare))
    q = _scatter(out, t, rng, flip, any_angle)
    return {'name': f'S{seed}', 'kind': kind, 'boxes': boxes, 't': t, 'play': play, 'kerf': kerf, **q}


def _scatter(out, t, rng, flip=True, any_angle=True):
    """把一块块板摊到图纸上：打乱顺序、随机翻面、随机转向，同时记下标准答案（图纸坐标 → 世界）。out：[(板, 轮廓, 不带装饰孔的轮廓)]"""
    parts, truth, tags, bares, comps = [], [], [], [], []
    order = list(range(len(out)))
    rng.shuffle(order)
    for i in order:
        s, p, bare = out[i]
        M = _pose(s)
        F = np.eye(4)
        if flip and rng.random() < 0.5:                                # 图纸上画的是另一面
            F = np.diag([1.0, -1.0, -1.0, 1.0])
            F[2, 3] = t
            p = affinity.scale(p, 1, -1, origin=(0, 0))
            bare = affinity.scale(bare, 1, -1, origin=(0, 0))
        th = rng.choice([0, 90, 180, 270]) if not any_angle or rng.random() < 0.7 else rng.uniform(0, 360)
        c, q = math.cos(math.radians(th)), math.sin(math.radians(th))
        dx, dy = rng.uniform(-300, 300), rng.uniform(-300, 300)
        p = affinity.affine_transform(p, [c, -q, q, c, dx, dy])
        bare = affinity.affine_transform(bare, [c, -q, q, c, dx, dy])
        G = np.array([[c, -q, 0, dx], [q, c, 0, dy], [0, 0, 1, 0], [0, 0, 0, 1.0]])
        # 世界 = M · F · G⁻¹ · 图纸坐标
        W = M @ F @ np.linalg.inv(G)
        parts.append({'outer': [[round(x, 3), round(y, 3)] for x, y in list(p.exterior.coords)[:-1]],
                      'holes': [[[round(x, 3), round(y, 3)] for x, y in list(r.coords)[:-1]] for r in p.interiors], 'label': s.tag})
        bares.append({'outer': [list(x) for x in list(bare.exterior.coords)[:-1]], 'holes': [[list(x) for x in list(r.coords)[:-1]] for r in bare.interiors]})
        truth.append(W)
        tags.append(s.tag)
        comps.append(getattr(s, 'comp', 0))
    return {'parts': parts, 'bare': bares, 'truth': truth, 'comp': comps}


# ------------------------------------------------------------------ 切片插接（立体动物、灯罩、蛋格架、车架这类：两组互相垂直的曲面切片，半槽十字）

def _body(rng, X, Y, H):
    """一个形体：上表面、下表面高度（x、y 的函数）。"""
    kind = rng.choice(['dome', 'dome', 'body', 'wave', 'wave', 'bowl', 'block', 'hump'])
    p, a, b, f, g = rng.uniform(2, 4), rng.uniform(0.6, 1.6), rng.uniform(0.6, 1.6), rng.uniform(0, 6.3), rng.uniform(0, 6.3)

    def cap(x, y):
        u, v = abs(2 * x / X - 1) * 0.97, abs(2 * y / Y - 1) * 0.97
        return max(0.0, 1 - u ** p - v ** p) ** (1 / p)
    if kind == 'dome':
        return kind, lambda x, y: H * cap(x, y), lambda x, y: 0.0
    if kind == 'body':
        return kind, lambda x, y: H / 2 * (1 + cap(x, y)), lambda x, y: H / 2 * (1 - cap(x, y))
    if kind == 'wave':
        return kind, lambda x, y: H * (0.62 + 0.24 * math.sin(a * 3 * x / X + f) + 0.14 * math.sin(b * 3 * y / Y + g)), lambda x, y: 0.0
    if kind == 'bowl':
        return kind, lambda x, y: H * (0.45 + 0.55 * ((2 * x / X - 1) ** 2 + (2 * y / Y - 1) ** 2) / 2), lambda x, y: 0.0
    if kind == 'hump':
        return kind, lambda x, y: H * (0.5 + 0.5 * math.exp(-((x / X - 0.3) * 5) ** 2)) * (0.75 + 0.25 * math.sin(3.1 * y / Y)), lambda x, y: 0.0
    return kind, lambda x, y: H, lambda x, y: 0.0


def slices(seed: int):
    rng = random.Random(seed)
    t = rng.choice([2.0, 3.0, 3.0, 3.0, 4.0, 5.0])
    X, Y, H = round(rng.uniform(70, 280), 1), round(rng.uniform(60, 220), 1), round(rng.uniform(45, 180), 1)
    play, kerf = rng.choice([0.0, 0.0, 0.1, 0.2]), rng.choice([0.0, 0.0, 0.0, 0.1, 0.2])
    kind, top, bot = _body(rng, X, Y, H)

    def places(L, n):
        """n 个切片位置：一半等距，一半随意；两片之间至少隔 4 个板厚。"""
        m = 0.06 * L
        if rng.random() < 0.5:
            return [round(m + (L - 2 * m - t) * (k + 0.5) / n, 2) for k in range(n)]
        for _ in range(200):
            q = sorted(round(rng.uniform(m, L - m - t), 1) for _ in range(n))
            if all(b - a > 5 * t for a, b in zip(q, q[1:])):
                return q
        return None
    xs, ys = places(X, rng.randint(2, 7)), places(Y, rng.randint(1, 5))
    if not xs or not ys:
        return None
    frac = 0.5 if rng.random() < 0.75 else rng.uniform(0.38, 0.62)
    up, low = (rng.uniform(0, 0.15) * H, rng.choice([0, rng.uniform(0, 0.12) * H])) if rng.random() < 0.2 else (0.0, 0.0)      # 两组高低不一样：槽口不齐平

    def piece(f0, f1, L):
        """高度函数 → 轮廓；太薄的两头去掉。"""
        q = [L * k / 90 for k in range(91)]
        on = [v for v in q if f1(v) - f0(v) > 2.2 * t]
        if len(on) < 8:
            return None
        pts = [(v, f0(v)) for v in on] + [(v, f1(v)) for v in reversed(on)]
        return Polygon(pts).buffer(0).simplify(0.03)
    px = [piece(lambda y: bot(x + t / 2, y), lambda y: top(x + t / 2, y), Y) for x in xs]       # noqa: B023
    py = [piece(lambda x: bot(x, y + t / 2) - low, lambda x: top(x, y + t / 2) + up, X) for y in ys]       # noqa: B023
    if any(p is None or p.geom_type != 'Polygon' for p in px + py):
        return None
    cx, cy = [[] for _ in xs], [[] for _ in ys]
    e = play / 2
    for i, x in enumerate(xs):
        for j, y in enumerate(ys):
            a, b = px[i].bounds, py[j].bounds
            if not (a[0] < y and y + t < a[2] and b[0] < x and x + t < b[2]):
                if a[2] > y and a[0] < y + t and b[2] > x and b[0] < x + t:
                    return None                                          # 切片的尖端正好碰上：这个形体不合理
                continue
            z0, z1 = bot(x + t / 2, y + t / 2), top(x + t / 2, y + t / 2)
            if z1 - z0 < 5 * t:
                return None
            m = z0 + (z1 - z0) * frac
            cx[i].append(sbox(y - e, -999, y + t + e, m + e))               # x 片从下往上开槽，y 片从上往下开槽
            cy[j].append(sbox(x - e, m - e, x + t + e, 999))
    if any(not c for c in cx) or any(not c for c in cy):
        return None
    out = []
    for n, lst, cuts, at in ((0, px, cx, xs), (1, py, cy, ys)):
        for p, c, v in zip(lst, cuts, at):
            g = p.difference(unary_union(c))
            if kerf:
                g = g.buffer(kerf / 2, join_style=2)
            if g.geom_type != 'Polygon':
                return None
            s = Slab(n, v, (0, 0), (1, 1), t, 'slice-x' if n == 0 else 'slice-y')
            s.comp = 0
            out.append((s, g, g))
    return {'name': f'S{seed}', 'kind': 'slices', 'body': kind, 'boxes': False, 't': t, 'play': play, 'kerf': kerf, **_scatter(out, t, rng)}
