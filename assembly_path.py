"""装配路径：拼好以后，先装哪块、从哪个方向装进去（D 线，2027-01-01）.

拼得上不等于装得进去：几块板各自都卡得上，可是装到最后一块时可能被别的板挡住。这里把「怎么装」也算出来。

做法（拆解法）：从拼好的样子开始，试着把每块板沿一个方向直线移出去，一路上不能碰到剩下的板，能拆的先拆；
单块拆不动时，找「一起动就不碰」的最小一组（先拼好小件，再整体装上去）。拆的顺序倒过来就是装的顺序，方向也反过来。
一组都拆不动 = 这个设计用直线移动装不进去（要掰弯一点、斜着塞，或者设计本身装不上），把这几块报出来。

只考虑直线移动，不考虑转着装、掰弯了装；不算摩擦和手能不能伸进去。
弯板（活铰链）当成弯好以后的样子整个移动：它由一片片小平板组成，一起走。
"""
from __future__ import annotations

import math

import numpy as np

from assembler import Plate, pair_eval_many

MAX_STEPS = 260


def _skew(Mi, Mj):
    """两块板是不是斜着的（不垂直也不平行）。"""
    return 0.02 < abs(float(Mi[:3, 2] @ Mj[:3, 2])) < 0.999


def _hits(plates, poses, i, j, d, far, clear=0.8, pen=0.6, step=0.45):
    """板 i 沿方向 d 直线移出 far 毫米，中途会不会碰到板 j。pen：切缝误差内的重叠不算。

    斜着拼的板（多边形盒）：激光切的边是直上直下的，移到某个位置时角上会蹭过一条缝，连续重叠超过大半个板厚才算碰到。"""
    t = min(plates[i].t, plates[j].t)
    n = max(2, int(math.ceil((far - clear) / (t * step))) + 1)
    n = min(n, MAX_STEPS)
    s = np.linspace(clear, max(far, clear + 0.1), n)
    bad = np.zeros(n, bool)
    for c in range(0, n, 200):
        Ms = np.repeat(poses[i][None], len(s[c:c + 200]), 0)
        Ms[:, :3, 3] += s[c:c + 200, None] * d
        bad[c:c + 200] = pair_eval_many(plates[j], poses[j], plates[i], Ms)[0] > pen
    if bad.any() and _skew(poses[i], poses[j]):
        k = int(0.7 * t / max(s[1] - s[0], 1e-6)) + 1          # 连续这么多个取样点都重叠才算
        run = np.convolve(bad, np.ones(k, int), 'valid') if n >= k else np.zeros(1)
        return bool((run >= k).any())
    return bool(bad.any())


def _many(x):
    return x if isinstance(x, list) else [x]


class Path:
    def __init__(self, plates, poses, pen=0.6, clear=0.8):
        """plates：{板号: assembler.Plate}；poses：{板号: 4×4 世界矩阵}。弯板两边都是列表：弯好以后的一片片小平板和各自的位置。"""
        self.P = {i: _many(plates[i]) for i in poses}
        self.M = {i: _many(m) for i, m in poses.items()}
        self.ids = list(poses)
        self.pen, self.clear = pen, clear
        self.K = {i: [m[:3] @ p.corners for p, m in zip(self.P[i], self.M[i])] for i in self.ids}      # 每一片的 8 个角
        self.C = {i: np.concatenate(k, 1) for i, k in self.K.items()}
        self.LO = {i: np.array([k.min(1) for k in v]) for i, v in self.K.items()}
        self.HI = {i: np.array([k.max(1) for k in v]) for i, v in self.K.items()}
        self.block = {}
        self.dirs = self._directions()

    def _directions(self):
        """候选方向：所有板的法线（榫头插孔 / 指接都沿法线插），再加三个坐标轴。正反都算，重复的去掉。"""
        out = []
        big = {i: [m for p, m in zip(self.P[i], self.M[i]) if p.gross > 0.1 * sum(q.gross for q in self.P[i])] for i in self.ids}      # 弯板只看大的硬段
        for d in [m[:3, 2] for i in self.ids for m in big[i]] + [np.eye(3)[k] for k in range(3)]:
            d = d / np.linalg.norm(d)
            for v in (d, -d):
                if not any(float(v @ q) > 0.999 for q in out):
                    out.append(v)
        # 先向上，再水平，最后向下（人手上好装的方向在前）
        out.sort(key=lambda v: (-round(float(v[2]), 2), abs(round(float(v[0]), 2))))
        return out[:26]

    def blocked(self, i, j, k):
        """板 i 沿方向 k 直线移出去，会不会碰到板 j。"""
        r = self.block.get((i, j, k))
        if r is not None:
            return r
        d = self.dirs[k]
        a, b = self.C[i], self.C[j]
        far = float((d @ b).max() - (d @ a).min())            # 走这么远就完全错开了
        r = False
        if far > 0.3:
            for x in range(len(self.P[i])):
                lo, hi = self.LO[i][x], self.HI[i][x]          # 扫过的包围盒和 j 的包围盒不相交就不会碰
                slo, shi = np.minimum(lo, lo + d * far), np.maximum(hi, hi + d * far)
                near = ~((slo > self.HI[j] - 0.05).any(1) | (shi < self.LO[j] + 0.05).any(1))
                r = any(_hits([self.P[i][x], self.P[j][y]], [self.M[i][x], self.M[j][y]], 0, 1, d, far, self.clear, self.pen) for y in np.flatnonzero(near))
                if r:
                    break
        self.block[(i, j, k)] = r
        for q, v in enumerate(self.dirs):                      # i 沿 d 走碰 j = j 沿 -d 走碰 i
            if float(v @ d) < -0.999:
                self.block[(j, i, q)] = r
        return r

    def touching(self, i, rest):
        """和板 i 挨着 / 咬合的板。"""
        lo, hi = self.LO[i][:, None] - 0.4, self.HI[i][:, None] + 0.4
        return [j for j in rest if j != i and (~((lo > self.HI[j][None]).any(2) | (self.LO[j][None] > hi).any(2))).any()]

    def connected(self, rest):
        rest = list(rest)
        if len(rest) < 2:
            return True
        seen, st = {rest[0]}, [rest[0]]
        while st:
            for j in self.touching(st.pop(), rest):
                if j not in seen:
                    seen.add(j)
                    st.append(j)
        return len(seen) == len(rest)

    def closure(self, i, k, rest):
        """要让 i 沿方向 k 走，必须一起走的板。"""
        seen, st = {i}, [i]
        while st:
            a = st.pop()
            for j in rest:
                if j not in seen and self.blocked(a, j, k):
                    seen.add(j)
                    st.append(j)
        return seen

    def take_apart(self, rest):
        """拆解顺序：[(一起拿走的板, 方向号)]；拆不动时返回已拆的部分和剩下锁死的板。"""
        rest = set(rest)
        out = []
        # 底板（最低的、平躺的那块）留到最后拆 = 装的时候第一块放
        flat = [i for i in rest if len(self.M[i]) == 1 and abs(float(self.M[i][0][2, 2])) > 0.95]
        area = {i: sum(p.gross for p in self.P[i]) for i in rest}
        base = min(flat or rest, key=lambda i: (round(float(self.C[i][2].mean()), 1), -area[i]))
        while len(rest) > 1:
            best = None
            for k, d in enumerate(self.dirs):                  # 方向按「先朝上」排好了：这个方向有好拆的就不再看后面的方向
                if best is not None and best[0][:2] == (True, True) and round(float(d[2]), 2) < best[0][2]:
                    break
                for i in sorted(rest):
                    if any(self.blocked(i, j, k) for j in rest if j != i):
                        continue
                    # 好拆的优先：拿走后剩下的还连着；方向朝上；挨着的板少；位置高
                    sc = (self.connected(rest - {i}), i != base, round(float(d[2]), 2), -len(self.touching(i, rest)),
                          round(float(self.C[i][2].mean()), 1), -sum(p.area for p in self.P[i]))
                    if best is None or sc > best[0]:
                        best = (sc, {i}, k)
            if best is None:                                   # 单块拆不动：找最小的一组一起走
                for k, d in enumerate(self.dirs):
                    for i in sorted(rest):
                        g = self.closure(i, k, rest)
                        if len(g) < len(rest):
                            sc = (-min(len(g), len(rest) - len(g)), round(float(d[2]), 2))
                            if best is None or sc > best[0]:
                                best = (sc, g, k)
            if best is None:
                return out, rest
            _sc, g, k = best
            out.append((sorted(g), k))
            rest -= g
        return out, set()

    def plan(self):
        """装配步骤（从第一块开始）和锁死的板：[{'parts', 'dir'（装进去时移动的方向）, 'dist'（从多远移进来）, 'sub'（一组的话，这组自己的步骤）}]。"""
        seq, stuck = self.take_apart(self.ids)
        gone = {i for g, _k in seq for i in g}
        steps = [{'parts': sorted(i for i in self.ids if i not in gone), 'dir': None, 'dist': 0.0, 'sub': None}]
        for g, k in reversed(seq):
            sub = None
            if len(g) > 1:
                s2, _st = self.take_apart(g)
                sub = [{'parts': sorted(set(g) - {i for h, _ in s2 for i in h}), 'dir': None}]
                sub += [{'parts': h, 'dir': (-self.dirs[q]).round(4).tolist()} for h, q in reversed(s2)]
            d = self.dirs[k]
            own = np.concatenate([self.C[i] for i in g], 1)
            dist = max(float((d @ self.C[j]).max() - (d @ own).min()) for j in self.ids if j not in g)
            steps.append({'parts': g, 'dir': (-d).round(4).tolist(), 'dist': round(max(dist, 0.0), 1), 'sub': sub})
        return steps, sorted(stuck) if len(stuck) > 1 else []


def verify(plates, poses, steps):
    """独立核对：按步骤重放，每一步把要装的板从远处沿方向移进来，和已经装好的板都不能碰。返回 [(步骤号, 板, 碰到的板)]。"""
    P, M = {i: _many(p) for i, p in plates.items()}, {i: _many(m) for i, m in poses.items()}
    K = {i: np.concatenate([m[:3] @ p.corners for p, m in zip(P[i], M[i])], 1) for i in M}
    done = list(steps[0]['parts'])
    bad = []
    for n, s in enumerate(steps[1:], 1):
        d = -np.array(s['dir'])
        for i in s['parts']:
            for j in done:
                far = float((d @ K[j]).max() - (d @ K[i]).min())
                if far <= 0.3:
                    continue
                if any(_hits([p, q], [x, y], 0, 1, d, far + 1.0, step=0.3) for p, x in zip(P[i], M[i]) for q, y in zip(P[j], M[j])):
                    bad.append((n, i, j))
        done += s['parts']
    return bad


def groups_of(path: Path):
    """摆好的板按「挨着」分成几件（盒身和盒盖各是一件），大的在前。"""
    rest, out = list(path.ids), []
    while rest:
        seen, st = {rest[0]}, [rest[0]]
        while st:
            for j in path.touching(st.pop(), rest):
                if j not in seen:
                    seen.add(j)
                    st.append(j)
        out.append(sorted(seen))
        rest = [i for i in rest if i not in seen]
    return sorted(out, key=lambda g: (-len(g), g))


def bodies(parts: list[dict], t: float, poses: dict, bends: dict | None = None):
    """({板下标: Plate 或弯板的一片片}, {板下标: 4×4 或弯板每一片的位置})。bends：{板下标: assembly_bend 的弯法}。"""
    plates, M = {}, {}
    for i, m in poses.items():
        m = np.asarray(m, float)
        if bends and i in bends:
            import assembly_bend
            ps = assembly_bend.pieces(parts[i], m, bends[i], t)
            plates[i], M[i] = [Plate(o, h, t, i) for o, h, _m, _hard in ps], [x[2] for x in ps]
        else:
            plates[i], M[i] = Plate(parts[i]["outer"], parts[i].get("holes"), t, i), m
    return plates, M


def plan(parts: list[dict], t: float, poses: dict, bends: dict | None = None) -> dict:
    """对外接口。parts：[{"outer", "holes"}]；poses：{板下标: 4×4 世界矩阵}（没摆好的板不要放进来）；bends：弯板的弯法。

    返回 {"steps": [{"parts": [板下标], "dir": [x, y, z] 或 None（第一块，放在桌上）, "dist": mm, "sub": [...] 或 None, "group": 第几件}],
          "stuck": [直线移动装不进去的板], "groups": 一共几件}。方向是装进去时移动的方向（z 朝上）。
    """
    plates, M = bodies(parts, t, poses, bends)
    steps, stuck = [], []
    gs = groups_of(Path(plates, M))
    for n, g in enumerate(gs):
        if len(g) < 2:
            continue
        s, st = Path(plates, {i: M[i] for i in g}).plan()
        steps += [{**x, "group": n} for x in s]
        stuck += st
    return {"steps": steps, "stuck": stuck, "groups": len(gs)}


_WORDS = ((0, 1, "从左往右"), (0, -1, "从右往左"), (1, 1, "从前往后"), (1, -1, "从后往前"), (2, 1, "从下往上"), (2, -1, "从上往下"))


def direction_name(d) -> str:
    """方向 → 中文（3D 视图里：x 向右，y 向后，z 向上）。"""
    for a, s, w in _WORDS:
        if d[a] * s > 0.98:
            return w
    return "斜着" + ("往下" if d[2] < -0.3 else "往上" if d[2] > 0.3 else "")
