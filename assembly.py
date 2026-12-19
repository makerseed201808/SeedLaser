"""按卡榫边自动装配（D 线）.

输入是 model3d.Recorder 给每块板记下的指接卡榫（part["joints"]，名义坐标）：
    f  凸齿边：a → b 是齿根那条线（板的名义边界），齿朝板外伸出一个板厚
    F  凹齿边：a → b 是板的外边界，凹口朝板内切进一个板厚
    h  一排插孔：a → b 是这排孔的中线（孔宽 = 板厚）

配合规则（都是直角）：
    f ↔ F  转角：凸齿板立在凹齿板的边上，凸齿板的厚度正好占住凹齿板边上那一个板厚的带子
    f ↔ h  T 型：凸齿板立在另一块板的板面上，齿插进那排孔，凸齿板的厚度以孔的中线为中心

做法：长度和齿距相同的 f 与 F / h 都算候选配对，每对有 4 种摆法（沿边正 / 反 × 立在板的哪一面）；
从已经摆好的板出发，一块块地试候选摆法，要求和已摆好的板零穿透，优先选同时对上最多条边的摆法；
选错会让后面的板摆不上，所以带有限步数的回溯。坐标约定和 model3d 一样：板件局部 (u, v, w)，w ∈ [0, t]。
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np

LEN_TOL = 0.05          # mm：两条边长度差在这以内才算能配
COLLIDE_MAX = 3         # 和 model3d.pose_report 一样：穿透取样点多于这个数算穿透
WORK_BUDGET = 8000      # 一个模型的穿透检查工作量上限（按取样点数累计而不是按时间：结果不随电脑快慢变）
MIN_GROUP = 4           # 从头摆时一组至少要有这么多块板（除非有卡榫的板全都摆上了）
MAX_PARTS = 80


def _unit(v):
    n = math.hypot(v[0], v[1])
    return (v[0] / n, v[1] / n) if n > 1e-9 else (0.0, 0.0)


class _Feat:
    __slots__ = ("pi", "fi", "k", "a", "b", "d", "n", "len", "sig", "out")

    def __init__(self, pi, fi, j, poly):
        self.pi, self.fi, self.k = pi, fi, j["k"]
        self.a = (float(j["a"][0]), float(j["a"][1]))
        self.b = (float(j["b"][0]), float(j["b"][1]))
        self.d = _unit((self.b[0] - self.a[0], self.b[1] - self.a[1]))
        self.n = (-self.d[1], self.d[0])          # 方向的左手边
        self.len = float(j["len"])
        self.sig = tuple(j.get("sig") or ())
        self.out = None                           # f / F：指向板外的单位向量（板面内）
        if self.k in "fF":
            self.out = _outward(self, poly)


def _outward(f: _Feat, poly) -> tuple[float, float] | None:
    """沿边取几个点，往两侧各探 1.3 个板厚左右，材料多的一侧是板内."""
    import shapely
    L = math.hypot(f.b[0] - f.a[0], f.b[1] - f.a[1])
    if L < 1e-6:
        return None
    score = 0
    for depth in (2.0, 4.0, 7.0):
        ts = np.linspace(0.08, 0.92, 9)
        xs = f.a[0] + f.d[0] * L * ts
        ys = f.a[1] + f.d[1] * L * ts
        left = shapely.contains_xy(poly, xs + f.n[0] * depth, ys + f.n[1] * depth).sum()
        right = shapely.contains_xy(poly, xs - f.n[0] * depth, ys - f.n[1] * depth).sum()
        score += int(left) - int(right)
    if score == 0:
        return None
    return (-f.n[0], -f.n[1]) if score > 0 else f.n


def _frame(x, y, z, o):
    m = np.eye(4)
    m[:3, 0], m[:3, 1], m[:3, 2], m[:3, 3] = x, y, z, o
    return m


def _mates(m: _Feat, g: _Feat, t: float) -> list[np.ndarray]:
    """凸齿边 m 配到 g（凹齿边或一排插孔）：返回若干 4×4（m 所在板的局部 → g 所在板的局部）."""
    if m.out is None or (g.k == "F" and g.out is None):
        return []
    dA = np.array([m.d[0], m.d[1], 0.0])
    oA = np.array([m.out[0], m.out[1], 0.0])
    kA = np.cross(dA, oA)                         # = c · ẑ
    c = 1.0 if kA[2] > 0 else -1.0
    FA_a = _frame(dA, oA, kA, (m.a[0], m.a[1], 0.0))
    FA_b = _frame(dA, oA, kA, (m.b[0], m.b[1], 0.0))
    dB = np.array([g.d[0], g.d[1], 0.0])
    ez = np.array([0.0, 0.0, 1.0])
    ga = np.array([g.a[0], g.a[1], 0.0])
    gb = np.array([g.b[0], g.b[1], 0.0])
    inward = None if g.k == "h" else -np.array([g.out[0], g.out[1], 0.0])
    out = []
    for sig in (1.0, -1.0):
        X = sig * dB
        for s in (1.0, -1.0):
            Y = s * ez
            Z = np.cross(X, Y)
            e = c * Z                              # 凸齿板的厚度方向落在 g 板面内的哪一边
            # 沿边对齐：正向时 m.a ↔ g.a，反向时 m.a ↔ g.b（用 m.b ↔ g.a 来算，两端长度差均摊不了，取起点）
            anchor = ga if sig > 0 else gb
            if g.k == "h":
                o = anchor - (t / 2.0) * e
            else:
                o = anchor if float(e @ inward) > 0 else anchor + t * inward
            o = o + (0.0 if s > 0 else t) * ez
            T = _frame(X, Y, Z, o)
            out.append(T @ np.linalg.inv(FA_a))
    return out


def _key(M: np.ndarray) -> bytes:
    """摆法的指纹：矩阵量化到 0.05 之后的字节串（同一种摆法从不同的边算出来只差浮点误差，指纹相同）."""
    return np.round(M[:3].ravel() * 20.0 + 0.137).astype(np.int32).tobytes()


class Solver:
    def __init__(self, parts: list[dict], t: float, solid_cls: Any):
        self.t = float(t)
        self.parts = parts
        self.solids = []
        self.feats: list[list[_Feat]] = []
        for i, p in enumerate(parts):
            s = solid_cls(p, self.t)
            self.solids.append(s)
            fl = []
            joints = p.get("joints") or []
            if any(j["k"] == "X" for j in joints):
                joints = []                       # 带活铰链的板要弯起来才能装，留给第三阶段
            for fi, j in enumerate(joints):
                if j["k"] in "fF" and abs(float(j.get("angle", 90)) - 90) > 0.01:
                    continue                      # 非直角的指接留给第二阶段
                f = _Feat(i, fi, j, s.poly)
                if f.k == "h" or f.out is not None:
                    fl.append(f)
            self.feats.append(fl)
        # 候选配对：links[(pi, fi)] = [(另一端的特征, 是否本端是凸齿)]
        self.links: dict[tuple[int, int], list[_Feat]] = {}
        self.rel_cache: dict[tuple[int, int, int, int], list[np.ndarray]] = {}
        self.inv_cache: dict[tuple[int, int, int, int], list[np.ndarray]] = {}
        males = [f for fl in self.feats for f in fl if f.k == "f"]
        targets = [f for fl in self.feats for f in fl if f.k in "Fh"]
        for m in males:
            for g in targets:
                if g.pi == m.pi or abs(g.len - m.len) > LEN_TOL:
                    continue
                if m.sig and g.sig and (abs(m.sig[0] - g.sig[0]) > 0.01 or abs(m.sig[1] - g.sig[1]) > 0.01):
                    continue
                self.links.setdefault((m.pi, m.fi), []).append(g)
                self.links.setdefault((g.pi, g.fi), []).append(m)
        self.neigh: list[set[int]] = [set() for _ in parts]
        for (pi, _fi), others in self.links.items():
            for o in others:
                self.neigh[pi].add(o.pi)
        self.work = 0
        self.best: tuple[tuple, dict, list] | None = None
        self.nodes = 0

    # ------------------------------------------------------------ 几何

    def rels(self, m: _Feat, g: _Feat) -> list[np.ndarray]:
        key = (m.pi, m.fi, g.pi, g.fi)
        r = self.rel_cache.get(key)
        if r is None:
            r = _mates(m, g, self.t)
            self.rel_cache[key] = r
        return r

    def poses_via(self, f: _Feat, o: _Feat, Mo: np.ndarray) -> list[np.ndarray]:
        """特征 f 所在的板，靠 f ↔ o 这一对连到已摆好的板（o 所在板的世界矩阵 Mo）时的候选世界矩阵."""
        if f.k == "f":
            return [Mo @ r for r in self.rels(f, o)]
        key = (f.pi, f.fi, o.pi, o.fi)
        inv = self.inv_cache.get(key)
        if inv is None:
            inv = [np.linalg.inv(r) for r in self.rels(o, f)]
            self.inv_cache[key] = inv
        return [Mo @ r for r in inv]

    def collides(self, qi: int, M: np.ndarray, placed: dict[int, np.ndarray]) -> tuple[bool, int]:
        s = self.solids[qi]
        s.place(M)
        w = s.world
        if w.shape[1] == 0:
            return False, 0
        lo, hi = w[:3].min(1), w[:3].max(1)
        con = 0
        for ri, Mr in placed.items():
            r = self.solids[ri]
            if r.M is None or r.M is not Mr:
                r.place(Mr)
            wr = r.world
            if wr.shape[1] == 0:
                continue
            lo_r, hi_r = wr[:3].min(1), wr[:3].max(1)
            if (lo > hi_r + 2 * self.t).any() or (lo_r > hi + 2 * self.t).any():
                continue
            self.work += (s.local.shape[1] + r.local.shape[1]) / 3000.0     # 取样点多的板算得慢，多记一些
            c1, n1 = s.hits(r)
            c2, n2 = r.hits(s)
            if c1 + c2 > COLLIDE_MAX:
                return True, 0
            con += n1 + n2
        return False, con

    # ------------------------------------------------------------ 搜索

    def raw_poses(self, qi: int, placed: dict[int, np.ndarray], used: set) -> dict[bytes, tuple[np.ndarray, list]]:
        """板 qi 靠还没用掉的配对连到已摆好的板时的全部候选：{指纹: (世界矩阵, [(本板特征, 对方特征)...])}（不查穿透）."""
        cands: dict[bytes, tuple[np.ndarray, list]] = {}
        for f in self.feats[qi]:
            if (qi, f.fi) in used:
                continue
            for o in self.links.get((qi, f.fi), ()):
                if o.pi not in placed or (o.pi, o.fi) in used:
                    continue
                for M in self.poses_via(f, o, placed[o.pi]):
                    k = _key(M)
                    c = cands.get(k)
                    if c is None:
                        cands[k] = (M, [(f, o)])
                    elif not any(pf is f or po is o for pf, po in c[1]):
                        c[1].append((f, o))
        return cands

    def closure(self, qi: int, M: np.ndarray, placed: dict[int, np.ndarray], used: set) -> int:
        """把 qi 摆在 M 之后，还没摆的板里有多少条边能在「同时对上 qi」的摆法下对上已摆好的板（转角能合上）."""
        n = 0
        for ri in self.neigh[qi]:
            if ri in placed or ri == qi:
                continue
            via_q = set()
            for f in self.feats[ri]:
                for o in self.links.get((ri, f.fi), ()):
                    if o.pi == qi and (qi, o.fi) not in used:
                        via_q.update(_key(x) for x in self.poses_via(f, o, M))
            if not via_q:
                continue
            raw = self.raw_poses(ri, placed, used)
            # 那块板同一种摆法还同时对上几条已摆好的边：越多说明 qi 这样摆和大家越一致
            n += max((len(raw[k][1]) for k in via_q if k in raw), default=0)
        return n

    def options(self, qi: int, placed: dict[int, np.ndarray], used: set) -> list[tuple]:
        """板 qi 不穿透的候选摆法：[(同时对上的边数, 能合上的转角数, 接触点数, 世界矩阵, 配对)]，好的在前."""
        cands = sorted(self.raw_poses(qi, placed, used).values(), key=lambda c: -len(c[1]))
        out = []
        top = None
        for M, pairs in cands:
            if top is not None and len(pairs) < top:
                break                              # 只在并列最好的摆法里挑（省穿透检查）
            hit, con = self.collides(qi, M, placed)
            if hit:
                continue
            top = len(pairs)
            out.append((len(pairs), 0, con, M, pairs))
        if out and (len(out) > 1 or out[0][0] < 2):
            # 定不下来的时候（只对上一条边，或者有几种并列的摆法，比如隔板朝上还是朝下）看哪种摆法能让后面的板合上转角
            out = [(n, self.closure(qi, M, placed, used), con, M, ps) for n, _c, con, M, ps in out]
        if len(out) > 1:
            # 还并列的话选离已摆好的板近的（装在盒子里面，而不是从外面贴上去）
            ctr = np.mean([(Mi @ self.solids[i].local.mean(1))[:3] for i, Mi in placed.items()
                           if self.solids[i].local.shape[1]], axis=0)
            loc = self.solids[qi].local.mean(1)

            def far(M):
                return round(float(np.linalg.norm((M @ loc)[:3] - ctr)), 3)
            out.sort(key=lambda x: (-x[0], -x[1], far(x[3]), -x[2]))
        return out

    def complete(self, placed: dict[int, np.ndarray], used: set) -> bool:
        """能走到的板都摆上了，而且它们的每条凸齿边都对上了."""
        if len(placed) < self.reachable:
            return False
        return all((i, f.fi) in used for i in placed for f in self.feats[i] if f.k == "f")

    def search(self, placed: dict[int, np.ndarray], used: set, pairs: list) -> bool:
        self.nodes += 1
        score = (len(pairs), len(placed))
        if self.best is None or score > self.best[0]:
            self.best = (score, dict(placed), list(pairs))
        if self.complete(placed, used):
            return True
        if self.work > WORK_BUDGET:
            return True
        frontier = [i for i in range(len(self.parts)) if i not in placed and self.neigh[i] & placed.keys()]
        pick = None
        for qi in frontier:
            opts = self.options(qi, placed, used)
            if not opts:
                continue
            # 先摆约束最多的：同时对上的边多、并列的摆法少、接触多
            ties = sum(1 for o in opts if o[0] == opts[0][0])
            key = (opts[0][0], opts[0][1], -ties, opts[0][2])
            if pick is None or key > pick[0]:
                pick = (key, qi, opts)
            if self.work > WORK_BUDGET:
                break
        if pick is None:
            return False
        _key, qi, opts = pick
        head = (opts[0][0], opts[0][1])
        for k, (n, clo, _con, M, ps) in enumerate(opts):
            # 回溯只用在并列的摆法上（朝上还是朝下定不了），最多换一次
            if k >= 2 or (k >= 1 and (n, clo) < head):
                break
            placed[qi] = M
            add = [(qi, f.fi) for f, _o in ps] + [(o.pi, o.fi) for _f, o in ps]
            used.update(add)
            pairs.extend(ps)
            done = self.search(placed, used, pairs)
            del pairs[len(pairs) - len(ps):]
            used.difference_update(add)
            del placed[qi]
            if done:
                return True
        return False

    def run(self, seeds: dict[int, np.ndarray], skip: set | None = None) -> tuple[dict[int, np.ndarray], list]:
        """seeds：已经摆好的板（下标 → 世界矩阵）。skip：不参与的板。返回（全部摆好的板, 对上的配对）."""
        self.area = [float(s.poly.area) for s in self.solids]
        self.skip = skip or set()
        # 从种子出发沿候选配对能走到的板数（搜索的上限）
        seen = set(seeds)
        stack = list(seeds)
        while stack:
            for nb in self.neigh[stack.pop()]:
                if nb not in seen:
                    seen.add(nb)
                    stack.append(nb)
        self.reachable = len(seen)
        self.best = None
        self.search(dict(seeds), set(), [])
        _score, placed, pairs = self.best
        # 只留靠得住的板，反复筛到不再变化：
        #   1. 至少和两块别的板对上——只靠一条边连着的板有好几种摆法（朝上 / 朝下……），不能确定；
        #   2. 没有「悬空的凸齿边」——凸齿边没对上、而已摆好的板上明明有空着的凹齿边 / 插孔能配它，多半是这块板摆错了地方。
        keep = set(placed)
        while True:
            live = [(f, o) for f, o in pairs if f.pi in keep and o.pi in keep]
            nb: dict[int, set[int]] = {i: set() for i in keep}
            for f, o in live:
                nb[f.pi].add(o.pi)
                nb[o.pi].add(f.pi)
            drop = {i for i in keep if i not in seeds and len(nb[i]) < 2}
            if not drop:
                taken = {(f.pi, f.fi) for f, _o in live} | {(o.pi, o.fi) for _f, o in live}
                for i in keep:
                    if i in seeds:
                        continue
                    for f in self.feats[i]:
                        if f.k == "f" and (i, f.fi) not in taken and any(
                                o.pi in keep and (o.pi, o.fi) not in taken for o in self.links.get((i, f.fi), ())):
                            drop.add(i)
                            break
            if not drop:
                break
            keep -= drop
        placed = {i: M for i, M in placed.items() if i in keep}
        pairs = [(f, o) for f, o in pairs if f.pi in keep and o.pi in keep]
        for i, M in placed.items():
            self.solids[i].place(M)
        return placed, pairs


def pick_root(solver: Solver, skip=()) -> int | None:
    """从哪块板开始：优先标了底板的，其次候选配对最多、面积最大的."""
    best = None
    for i, p in enumerate(solver.parts):
        if not solver.neigh[i] or i in skip:
            continue
        label = (p.get("label") or "").strip().lower()
        key = (label in ("bottom", "base", "floor"), len(solver.neigh[i]), float(solver.solids[i].poly.area))
        if best is None or key > best[0]:
            best = (key, i)
    return None if best is None else best[1]


_FLAT_WORDS = {"bottom", "top", "base", "floor", "lid", "shelf", "horizontal"}
_STAND_WORDS = {"left", "right", "front", "back", "wall", "side", "vertical"}


def _upright(solver: Solver, placed: dict[int, np.ndarray]) -> np.ndarray:
    """给整组找一个「正着放」的朝向：返回要左乘到每块板世界矩阵上的 4×4.

    在 6 个轴向里选「上」，按分数：
      1. 立着的板在图纸上是不是正着画的——生成器画墙板时一般宽在 x、高在 y，所以立着的板的图纸 y 方向大多就是「上」
         （按面积加权，朝上加分、朝下减分）；
      2. 最下面有一块平躺的板当底（加分），顶上没有板（开口朝上，再加一点）；
      3. 没有任何一块板的板面朝着这个方向（塔、管子的轴向），立起来（加一点）；
      4. 生成器给板起的名字（bottom / top / shelf 应该平躺，left / right / front / back / wall 应该立着；bottom 在下、top 在上）——
         有名字时这一条分量最重。
    """
    # 先把坐标轴对到「和最多的板对齐」的那块板上（起点板可能是斜着的隔板或屋顶，整组会跟着歪）：
    # 以某块板的三个方向当坐标轴时，板面法线和其中一个轴平行的板最多（一样多时比总面积）
    def aligned(i):
        R = placed[i][:3, :3]
        hit = [j for j, Mj in placed.items() if np.abs(R.T @ Mj[:3, 2]).max() > 0.999]
        return len(hit), round(sum(solver.area[j] for j in hit), 3), solver.area[i]
    big = max(placed, key=aligned)
    A = np.eye(4)
    A[:3, :3] = placed[big][:3, :3].T
    placed = {i: A @ M for i, M in placed.items()}
    for i, M in placed.items():
        solver.solids[i].place(M)
    pts = np.concatenate([solver.solids[i].world[:3] for i in placed], axis=1)
    lo, hi = pts.min(1), pts.max(1)
    t = solver.t
    total = sum(solver.area[i] for i in placed) or 1.0
    best = None
    for axis in range(3):
        for sign in (-1.0, 1.0):                  # sign：「下」在这个轴的哪一头
            up = np.zeros(3)
            up[axis] = -sign
            vote = 0.0
            for i, M in placed.items():
                if abs(M[axis, 2]) < 0.1:          # 板面的法线和「上」垂直：这块板是立着的
                    vote += solver.area[i] * float(M[:3, 1] @ up)

            def cover(side: float) -> float:
                a = 0.0
                for i, M in placed.items():
                    if abs(abs(M[axis, 2]) - 1) > 1e-3:
                        continue
                    pos = solver.solids[i].world[axis].mean()
                    edge = lo[axis] if side < 0 else hi[axis]
                    if abs(pos - edge) <= 1.5 * t:
                        a = max(a, solver.area[i])
                return a
            bottom, top = cover(sign), cover(-sign)
            # 生成器给板起的名字：bottom / top / shelf 这类应该平躺，left / right / front / back / wall 这类应该立着；
            # bottom 在下半、top 在上半
            label_hint = 0.0
            mid = (lo[axis] + hi[axis]) / 2.0
            for i, M in placed.items():
                words = set((solver.parts[i].get("label") or "").lower().replace("_", " ").split())
                flat, stand = words & _FLAT_WORDS, words & _STAND_WORDS
                if bool(flat) == bool(stand):
                    continue
                lying = abs(abs(M[axis, 2]) - 1) < 1e-3
                standing = abs(M[axis, 2]) < 0.1
                share = solver.area[i] / total
                label_hint += 2.0 * share * (1.0 if (lying if flat else standing) else -1.0)
                if lying and flat:
                    below = (solver.solids[i].world[axis].mean() - mid) * sign > 0     # 在「下」那一头
                    if words & {"bottom", "base", "floor"}:
                        label_hint += share * (1.0 if below else -1.0)
                    elif words & {"top", "lid"}:
                        label_hint += share * (-1.0 if below else 1.0)
            # 没有任何一块板的板面朝着这个方向（像塔、管子的轴向）：立起来
            free = 0.3 if all(abs(M[axis, 2]) < 0.9 for M in placed.values()) else 0.0
            score = vote / total + (0.25 if bottom > 0 else 0.0) + (0.1 if bottom > 0 and top == 0 else 0.0) + free + label_hint
            key = (round(score, 6), bottom, -(hi[axis] - lo[axis]))
            if best is None or key > best[0]:
                best = (key, axis, sign)
    _k, axis, sign = best
    # 把「下」转到 -z：选一个旋转 R，使 R·(sign·e_axis) = -e_z
    down = np.zeros(3)
    down[axis] = sign
    target = np.array([0.0, 0.0, -1.0])
    if np.allclose(down, target):
        R = np.eye(3)
    elif np.allclose(down, -target):
        R = np.diag([1.0, -1.0, -1.0])
    else:
        v = np.cross(down, target)
        vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
        R = np.eye(3) + vx + vx @ vx          # 90° 的罗德里格斯公式（down·target = 0）
    T = np.eye(4)
    T[:3, :3] = R
    p2 = R @ pts
    lo2, hi2 = p2.min(1), p2.max(1)
    if (hi2[1] - lo2[1]) > (hi2[0] - lo2[0]) + 1e-6:      # 长边沿 x
        Rz = np.array([[0.0, 1.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
        T[:3, :3] = Rz @ R
        p2 = Rz @ p2
        lo2, hi2 = p2.min(1), p2.max(1)
    # 取样点在板厚中间：最低点是底板的中面，所以底面在 lo - t/2；整体挪到和配方一样的位置（外表面在 -t）
    T[:3, 3] = -lo2 - np.array([t / 2.0, t / 2.0, t / 2.0])
    return T @ A


def solve(parts: list[dict], t: float, solid_cls: Any, seeds: dict[int, np.ndarray] | None = None) -> dict | None:
    """parts：参与装配的板（不含校准尺）。seeds 为空时自己选起点并把每一组摆正；一个模型可以拼成好几组（比如盒身和盒盖），
    各组沿 x 方向排开。

    返回 {"placed": {下标: 4×4 世界矩阵}, "pairs": [(板下标, 卡榫下标, 板下标, 卡榫下标)], "new": [新摆上的下标], "groups": 组数}，
    一块新板都摆不上时返回 None。
    """
    if len(parts) < 2 or len(parts) > MAX_PARTS:
        return None
    solver = Solver(parts, t, solid_cls)
    if not solver.links:
        return None
    fresh = not seeds
    if not fresh:
        placed, pairs = solver.run(seeds)
        new = [i for i in placed if i not in seeds]
        if not new:
            return None
        return {"placed": placed, "pairs": [(f.pi, f.fi, o.pi, o.fi) for f, o in pairs], "new": new, "groups": 1}
    all_placed: dict[int, np.ndarray] = {}
    all_pairs: list = []
    groups = 0
    x_next = 0.0
    excluded: set[int] = set()
    full_neigh = solver.neigh
    for _round in range(8):
        if solver.work > WORK_BUDGET:
            break
        # 剩下的板里再找一组：已经摆好的和试过当起点不成的都不参与
        solver.neigh = [set() if i in all_placed else (nb - all_placed.keys()) for i, nb in enumerate(full_neigh)]
        root = pick_root(solver, excluded | all_placed.keys())
        if root is None:
            break
        placed, pairs = solver.run({root: np.eye(4)}, skip=set(all_placed))
        jointed = sum(1 for nb in full_neigh if nb)
        if len(placed) < min(MIN_GROUP, max(3, jointed)):
            excluded.add(root)
            if solver.work > WORK_BUDGET:
                break
            continue
        T = _upright(solver, placed)
        placed = {i: T @ M for i, M in placed.items()}
        for i, M in placed.items():
            solver.solids[i].place(M)
        xs = np.concatenate([solver.solids[i].world[0] for i in placed])
        shift = np.eye(4)
        shift[0, 3] = x_next
        if groups:
            placed = {i: shift @ M for i, M in placed.items()}
        x_next += float(xs.max() - xs.min()) + 2 * t + 30.0
        all_placed.update(placed)
        all_pairs.extend(pairs)
        groups += 1
    solver.neigh = full_neigh
    if not all_placed:
        return None
    return {"placed": all_placed, "pairs": [(f.pi, f.fi, o.pi, o.fi) for f, o in all_pairs],
            "new": list(all_placed), "groups": groups}
