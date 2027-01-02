"""SeedBoxes 3D 模型与局部修改.

boxes 的 Surface 会把每个零件（一次 move(before=True) 到 move(after) 之间画的
东西）存成独立的 Part。我们在渲染时给实例挂钩 move / rectangularWall，记录：
  - 每个 Part 的局部坐标系矩阵（ctx._m）
  - rectangularWall 的名义尺寸 (x, y)、四条边类型
这样就能把每块板的精确轮廓（含卡榫）换算到「名义矩形」坐标系
（左下角为原点、单位 mm、y 向上），再按组装配方摆到 3D 里。

不修改 boxes 上游源码：全部通过实例属性覆盖实现。
"""
from __future__ import annotations

import math
from functools import lru_cache as functools_lru_cache
from dataclasses import dataclass, field
from typing import Any

from affine import Affine

# boxes Color 常量（避免循环导入，直接写值）
_ANNOTATION_RGB = (1.0, 0.0, 0.0)
_ETCH_RGBS = {(0.0, 1.0, 0.0), (0.0, 1.0, 1.0)}

_BEZIER_STEPS = 8
_EPS = 1e-3


@dataclass
class PartInfo:
    """一块零件的记录信息."""

    part: Any                      # boxes.drawing.Part
    kind: str                      # "rect"（rectangularWall）或 "other"
    matrix: Affine                 # 名义坐标 → 图纸坐标
    width: float                   # 名义宽度（rect）或整体宽度（other）
    height: float
    edges: str = ""                # rect：底、右、顶、左 四条边的类型字符
    label: str = ""
    seq: int = 0                   # 绘制顺序
    edge_objs: list = field(default_factory=list)
    split: int = 0                 # 一次画了好几块板、拆出来的第几块（2 起）；0 = 没拆或者是第一块


_EDGE_HOOKS_INSTALLED = False


def _install_edge_hooks() -> None:
    """让指接卡榫的两种画法在画的时候通知当前的 Recorder（D 线：按卡榫边自动装配）.

    生成器里有不少边是临时建的实例（不在 box.edges 里），实例属性覆盖盖不住，所以在类上套一层：
    没有 Recorder 在记录时（box 上没有 _seed_recorder）原样调用，画出来的图不变。不改 boxes 的源码文件。
    """
    global _EDGE_HOOKS_INSTALLED
    if _EDGE_HOOKS_INSTALLED:
        return
    _EDGE_HOOKS_INSTALLED = True
    import boxes.edges as be

    def wrap(cls, kind):
        orig = cls.__call__

        def hooked(self, *a, **kw):
            rec = getattr(getattr(self, "boxes", None), "_seed_recorder", None)
            if rec is not None:
                try:
                    rec._joint_event(kind, self, a, kw)
                except Exception:
                    pass  # 记录失败不能影响正常渲染
            return orig(self, *a, **kw)
        hooked._seed_orig = orig
        cls.__call__ = hooked

    wrap(be.FingerJointEdge, "edge")     # 凸齿 f / 凹齿 F（以及继承它们的边）
    wrap(be.FingerHoles, "holes")        # 板面上的一排插孔（h 边里的那排也走这里）
    wrap(be.FlexEdge, "flex")            # 活铰链：这块板要弯起来，不能当平板摆


def _finger_intervals(edge: Any, length: float, bolts: Any = None) -> list[list[float]]:
    """指接边 / 一排插孔上 A 齿（凸齿）占的区间，沿边从起点量（mm，不含 play）。和 boxes 的 FingerJointEdge / FingerHoles 画法一致：
    两头各留 leftover / 2，之后每个齿宽 finger、齿间 space；放不下正常的齿时画一个 leftover / 2 宽的小齿。"""
    st = edge.settings
    f, s = float(st.finger or 0), float(st.space or 0)
    t, play = float(st.thickness or 0), float(getattr(st, "play", 0) or 0)
    fingers, leftover = edge.calcFingers(length, bolts)
    if fingers == 0 and f and leftover > 0.75 * t and leftover > 4 * play:
        fingers = 1
        f = leftover = leftover / 2.0
    return [[round(leftover / 2.0 + i * (s + f), 4), round(leftover / 2.0 + i * (s + f) + f, 4)] for i in range(int(fingers))]


class Recorder:
    """挂到 boxes 实例上，记录每个零件的坐标系."""

    def __init__(self, box: Any) -> None:
        self.box = box
        self.infos: list[PartInfo] = []
        self._pending: list[dict] = []
        self.labels: dict[int, str] = {}            # 没经过 move() 的零件，从别处认回来的名字
        self.joint_events: list[dict] = []
        _install_edge_hooks()
        box._seed_recorder = self
        self._orig_move = box.move
        self._orig_rect = box.rectangularWall
        box.move = self._move           # 实例属性覆盖类方法
        box.rectangularWall = self._rect_wall

    # ------------------------------------------------------------ hooks

    def _rect_wall(self, x, y, edges="eeee", ignore_widths=[], *args, **kw):
        edges_list = list(edges) if isinstance(edges, str) else list(edges)
        self._pending.append({
            "kind": "rect", "x": float(x), "y": float(y),
            "edges": edges_list, "ignore": list(ignore_widths),
            "label": kw.get("label", ""),
        })
        depth = len(self._pending)
        try:
            return self._orig_rect(x, y, edges, ignore_widths, *args, **kw)
        finally:
            # move "only" 时不会消费 pending，这里统一清理
            del self._pending[depth - 1:]

    def _move(self, x, y, where, before=False, label=""):
        result = self._orig_move(x, y, where, before=before, label=label)
        try:
            self._record(x, y, where, before, label, result)
        except Exception:
            pass  # 记录失败不能影响正常渲染
        return result

    def _record(self, x, y, where, before, label, result) -> None:
        box = self.box
        if before and not result:
            pend = self._pending[-1] if self._pending and not self._pending[-1].get("used") else None
            m = box.ctx._m
            terms = (where or "").split()
            if pend is not None:
                pend["used"] = True
                edges = [box.edges.get(e, e) for e in pend["edges"]]
                dx = 0.0 if 7 in pend["ignore"] else edges[3].spacing()
                # 名义（内部）矩形：边线在内部空间外 startwidth 处，起笔点在 margin 处
                dy = edges[0].margin() + edges[0].startwidth()
                info = PartInfo(
                    part=box.surface._p, kind="rect",
                    matrix=m * Affine.translation(dx, dy),
                    width=pend["x"], height=pend["y"],
                    edges="".join((getattr(e, "char", None) or "?") for e in edges),
                    label=pend["label"] or label, edge_objs=edges,
                )
            else:
                w, h = float(x), float(y)
                if "rotated" in terms:
                    w, h = h, w
                info = PartInfo(part=box.surface._p, kind="other", matrix=m,
                                width=w, height=h, label=label)
            info.seq = len(self.infos)
            self.infos.append(info)

    def _joint_event(self, kind: str, edge: Any, a: tuple, kw: dict) -> None:
        """记下一条指接边 / 一排插孔：画在哪块板上、起点、方向、长度、齿的参数."""
        box = self.box
        st = edge.settings
        m = box.ctx._m
        if kind == "flex":
            length = float(a[0] if a else kw["x"])
            p0, p1 = m * (0.0, 0.0), m * (length, 0.0)
            k = "X"
        elif kind == "edge":
            length = float(a[0] if a else kw["length"])
            p0, p1 = m * (0.0, 0.0), m * (length, 0.0)
            k = "f" if edge.positive else "F"
        else:
            x, y = float(a[0]), float(a[1])
            length = float(a[2] if len(a) > 2 else kw["length"])
            ang = math.radians(float(a[3] if len(a) > 3 else kw.get("angle", 90)))
            p0 = m * (x, y)
            p1 = m * (x + length * math.cos(ang), y + length * math.sin(ang))
            k = "h"
        if length <= 0:
            return
        iv = None
        if k != "X":
            bolts = (a[1] if len(a) > 1 else kw.get("bedBolts")) if kind == "edge" else (a[4] if len(a) > 4 else kw.get("bedBolts"))
            iv = _finger_intervals(edge, length, bolts)
        self.joint_events.append({
            "part": box.surface._p, "k": k, "p0": p0, "p1": p1, "len": length,
            "sig": [round(float(getattr(st, n, 0) or 0), 4) for n in ("finger", "space", "surroundingspaces")],
            "angle": round(float(getattr(st, "angle", 90) or 0), 3),
            "iv": iv, "t": float(getattr(st, "thickness", 0) or 0), "play": float(getattr(st, "play", 0) or 0),
        })

    def joints_for(self, part: Any, inv: Affine) -> list[dict]:
        out = []
        for ev in self.joint_events:
            if ev["part"] is not part:
                continue
            a, b = inv * ev["p0"], inv * ev["p1"]
            out.append({"k": ev["k"], "a": [round(a[0], 4), round(a[1], 4)], "b": [round(b[0], 4), round(b[1], 4)],
                        "len": round(ev["len"], 4), "sig": ev["sig"], "angle": ev["angle"],
                        "iv": ev.get("iv"), "t": round(ev.get("t", 0.0), 4), "play": round(ev.get("play", 0.0), 4)})
        return out

    def detach(self) -> None:
        for name in ("move", "rectangularWall", "_seed_recorder"):
            self.box.__dict__.pop(name, None)

    # ------------------------------------------------------------ geometry

    def info_for(self, part: Any) -> PartInfo | None:
        # 同一个 Part 可能被多次 move（空 Part 复用）；取最后一次
        found = None
        for info in self.infos:
            if info.part is part:
                found = info
        return found

    def _regroup(self) -> None:
        """按「激光切下来是哪块板」重新分组：一条线落在哪块板里，就归哪块板。

        boxes 的 Part 是按画的先后分的，和板不总是一一对应：
          - 一次 move 里画好几块板（三角板 num=2、几段侧壁排在一起）→ 拆成各自的零件，清单和 3D 里才不会少板；
          - 画侧板中途又画了别的板（StackableBin 的侧板）→ 侧板的插孔留在了另一个零件里，还给侧板。
        只改分组，不改任何线条和位置。拆出来的零件排在最后，原有零件的序号（板件 id 由它来）不变。
        孔洞图案类的生成器画的是孔，不是板，不动。"""
        box = self.box
        if getattr(type(box), "ui_group", "") == "Holes":
            return
        from boxes.drawing import Part, Path
        t = float(getattr(box, "thickness", 3) or 3)
        every = []                                     # 每个零件：(序号, 零件, 它的记录, 线段, 板)
        for idx, part in enumerate(box.surface.parts):
            if not part.pathes:
                continue
            base = self.info_for(part)
            inv = ~base.matrix if base else Affine.identity()       # 和 extract 一样换到名义坐标里比大小：一样大的几块板，原来认哪块现在还认哪块
            subs, loose = [], []                       # [原来的 path, 这一小段的命令, 折线点, 是不是闭合的切割线]；没闭合的切割线
            for path in part.pathes:
                rgb = tuple(float(c) for c in path.params.get("rgb", (0, 0, 0)))
                cut = not _close_rgb(rgb, _ANNOTATION_RGB) and not any(_close_rgb(rgb, e) for e in _ETCH_RGBS)
                seg: list[list] = []
                for c in path.path:
                    if c[0] in "MT" or not seg:
                        seg.append([])
                    seg[-1].append(c)
                for cmds in seg:
                    pts = (_path_to_polylines(cmds) or [[(c[1], c[2]) for c in cmds]])[0]
                    subs.append([path, cmds, pts, cut and _is_closed(pts)])
                    if cut and not subs[-1][3] and len(pts) > 1:
                        loose.append(subs[-1])
            if len(loose) > 1:                         # 一圈轮廓分几截画（h 边的圆角板：每条边停一次笔去画拐角的插孔）：连起来的那一圈也是板
                for ring, mine in _join_open([q[2] for q in loose], 12 * t * t)[0]:
                    subs.append([None, [loose[i][1] for i in mine], [*ring, ring[0]], True])
            loops = sorted((q for q in subs if q[3]), key=lambda q: -abs(_area([inv * p for p in q[2][:-1]])))
            plates: list[list] = []                    # [轮廓, 外框, 命令（分几截画的是每一截的命令）]
            for _path, cmds, pts, _c in loops:
                b = _bbox(pts)
                if any(o[1][0] - 0.05 <= b[0] and o[1][1] - 0.05 <= b[1] and b[2] <= o[1][2] + 0.05 and b[3] <= o[1][3] + 0.05
                       and (_inside(pts[0], o[0]) or max(abs(x - y) for x, y in zip(b, o[1])) < 0.05) for o in plates):
                    continue                           # 在别的板里面（孔），或者同一个轮廓又画了一遍
                if abs(_area(pts[:-1])) < 12 * t * t or min(b[2] - b[0], b[3] - b[1]) < 2.2 * t:
                    continue                           # 插孔之类的小东西，不是板
                if any(b[0] < o[1][2] and o[1][0] < b[2] and b[1] < o[1][3] and o[1][1] < b[3]
                       and (any(_inside(q, o[0]) for q in pts) or any(_inside(q, pts[:-1]) for q in o[0])) for o in plates):
                    continue                           # 和别的板压在一起：是切到板边上的大孔，不是另一块板
                plates.append([pts[:-1], b, cmds])
            every.append((idx, part, base, subs, plates))

        def home(plates, pts):
            x, y = sum(q[0] for q in pts) / len(pts), sum(q[1] for q in pts) / len(pts)
            return next((k for k, q in enumerate(plates) if q[1][0] <= x <= q[1][2] and q[1][1] <= y <= q[1][3] and _inside((x, y), q[0])), None)
        put: dict[tuple, list] = {}                    # (第几个零件, 第几块板) → [(原来的 path, 命令)]
        moved = set()
        for n, (_idx, _part, _base, subs, plates) in enumerate(every):
            for path, cmds, pts, _c in subs:
                if path is None:
                    continue
                k = next((k for k, q in enumerate(plates) if q[2] is cmds or any(c is cmds for c in q[2])), None)
                if k is None:
                    k = home(plates, pts)
                to = (n, k or 0)
                if k is None and path.path[0][0] != "T":
                    for m, e in enumerate(every):
                        j = home(e[4], pts) if m != n else None
                        if j is not None:
                            to = (m, j)
                            moved |= {n, m}
                            if not plates and _base is not None and _base.label and not (e[2] and e[2].label):
                                self.labels[id(e[1])] = _base.label       # 板的名字也跟着插孔一起还回去
                            break
                old = put.setdefault(to, [])
                if old and old[-1][0] is path:
                    old[-1][1].extend(cmds)
                else:
                    old.append((path, list(cmds)))
        for n, (idx, part, base, _subs, plates) in enumerate(every):
            if len(plates) < 2 and n not in moved:
                continue
            part.pathes = [Path(cmds, dict(path.params)) for path, cmds in put.get((n, 0), [])]
            mine = [ev for ev in self.joint_events if ev["part"] is part]
            for k in range(1, len(plates)):
                new = Part("part")
                x0, y0, x1, y1 = plates[k][1]                  # 卡榫、活铰链的记录也跟着板走（记的是板边上的一条线）
                for ev in mine:
                    x, y = (ev["p0"][0] + ev["p1"][0]) / 2, (ev["p0"][1] + ev["p1"][1]) / 2
                    if x0 - 1 <= x <= x1 + 1 and y0 - 1 <= y <= y1 + 1:
                        ev["part"] = new
                new.pathes = [Path(cmds, dict(path.params)) for path, cmds in put[(n, k)]]
                box.surface.parts.append(new)
                self.infos.append(PartInfo(part=new, kind="other", matrix=base.matrix if base else Affine.identity(), width=0.0, height=0.0,
                                           label=base.label if base else "", seq=base.seq if base else 1000 + idx, split=k + 1))

    def extract(self) -> list[dict]:
        """返回每个有内容零件的几何（名义坐标系）."""
        box = self.box
        try:
            box.ctx.stroke()
        except Exception:
            pass
        try:
            self._regroup()
        except Exception:
            pass                       # 分不出来就照旧：每个零件只认最大的那块
        out = []
        for idx, part in enumerate(box.surface.parts):
            if not part.pathes:
                continue
            info = self.info_for(part)
            if info is None:
                # 没经过 move() 直接画的内容（部分生成器如此）：按图纸坐标处理
                is_ref = any(c[0] == "T" and "burn:" in str(c[4])
                             for path in part.pathes for c in path.path)
                info = PartInfo(part=part, kind="other", matrix=Affine.identity(),
                                width=0.0, height=0.0, seq=1000 + idx,
                                label="校准尺" if is_ref else self.labels.get(id(part), ""))
            inv = ~info.matrix
            loops_cut, loops_etch, open_lines, loose = [], [], [], []
            for path in part.pathes:
                rgb = tuple(float(c) for c in path.params.get("rgb", (0, 0, 0)))
                if _close_rgb(rgb, _ANNOTATION_RGB):
                    continue
                etch = any(_close_rgb(rgb, e) for e in _ETCH_RGBS)
                for poly in _path_to_polylines(path.path):
                    pts = [inv * p for p in poly]
                    if len(pts) < 2:
                        continue
                    closed = _is_closed(pts)
                    if closed:
                        gap = _dist(pts[0], pts[-1])
                        pts = pts[:-1]
                        if gap >= 0.05:
                            loose.append(pts)
                        (loops_etch if etch else loops_cut).append(pts)
                    else:
                        open_lines.append(pts)
            if len(open_lines) > 1:
                # 一圈轮廓分几截画（餐具篮的中间隔板：画完三条卡榫边停笔，再画提手）：首尾相接的连回一圈，不然这块板只剩提手孔
                joined, open_lines = _join_open(open_lines, 12 * float(getattr(box, "thickness", 3) or 3) ** 2)
                loops_cut += [ring for ring, _mine in joined]
            if not loops_cut:
                continue
            # 最大面积的闭合轮廓为外轮廓，其余为孔
            loops_cut.sort(key=lambda l: abs(_area(l)), reverse=True)
            outer = loops_cut[0]
            late = any(outer is l for l in loose)
            holes = _merge_holes([l for l in loops_cut[1:] if _inside(l[0], outer)])
            extra = [l for l in loops_cut[1:] if not _inside(l[0], outer)]
            bb = _bbox(outer)
            w = info.width or (bb[2] - bb[0])
            h = info.height or (bb[3] - bb[1])
            out.append({
                "index": idx, "seq": info.seq, "split": info.split, "late": late, "kind": info.kind,
                "w": round(w, 4), "h": round(h, 4),
                "edges": info.edges, "label": info.label,
                "outer": _round_pts(_ccw(outer)),
                "holes": [_round_pts(_cw(h)) for h in holes],
                "extra": [_round_pts(l) for l in extra],
                "etch": [_round_pts(l) for l in loops_etch],
                "lines": [_round_pts(l) for l in open_lines],
                "bbox": _bbox(outer),
                # 这块板上的指接卡榫（名义坐标）：k = f 凸齿边 / F 凹齿边 / h 一排插孔的中线 / X 活铰链段；a → b 是那条线
                "joints": self.joints_for(part, inv),
            })
        return out


# ------------------------------------------------------------------ helpers

def _join_open(lines, least, tol=0.11):
    """首尾相接的开放线连成一圈：([(连成的闭合轮廓, 用了第几条线)...], 剩下的线)。围起来的面积小于 least 的不算（活铰链的切缝、装饰线不动）。"""
    near: dict[tuple, list] = {}
    for i, l in enumerate(lines):
        for e in (0, -1):
            near.setdefault((round(l[e][0]), round(l[e][1])), []).append((i, e))
    used, loops = set(), []
    for i, l in enumerate(lines):
        if i in used:
            continue
        ring, mine = list(l), {i}
        while _dist(ring[0], ring[-1]) > tol:
            x, y = ring[-1]
            hit = next(((j, e) for dx in (0, -1, 1) for dy in (0, -1, 1) for j, e in near.get((round(x) + dx, round(y) + dy), ())
                        if j not in mine and j not in used and _dist(lines[j][e], ring[-1]) <= tol), None)
            if hit is None:
                break
            mine.add(hit[0])
            ring += (lines[hit[0]] if hit[1] == 0 else lines[hit[0]][::-1])[1:]
        if len(mine) > 1 and len(ring) > 3 and _dist(ring[0], ring[-1]) <= tol and abs(_area(ring[:-1])) >= least:
            used |= mine
            loops.append((ring[:-1], sorted(mine)))
    return loops, [l for i, l in enumerate(lines) if i not in used]


def _merge_holes(holes):
    """重叠的孔合并成一个（如 TypeTray 提手孔与隔板卡榫孔）。
    实际切割时它们本来就连通；不合并的话 3D 三角剖分会出错。"""
    if len(holes) < 2:
        return holes
    try:
        from shapely.geometry import Polygon
        from shapely.ops import unary_union
    except Exception:
        return holes
    polys = []
    for h in holes:
        try:
            pg = Polygon(h)
            if not pg.is_valid:
                pg = pg.buffer(0)
            if not pg.is_empty:
                polys.append(pg)
        except Exception:
            continue
    # 快速路径：互不相交时原样返回
    overlap = False
    for i in range(len(polys)):
        for j in range(i + 1, len(polys)):
            if polys[i].intersects(polys[j]):
                overlap = True
                break
        if overlap:
            break
    if not overlap:
        return holes
    merged = unary_union(polys)
    geoms = getattr(merged, "geoms", [merged])
    return [list(g.exterior.coords)[:-1] for g in geoms if not g.is_empty]


def _close_rgb(a, b) -> bool:
    return all(abs(x - y) < 1e-3 for x, y in zip(a, b))


def _dist(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _is_closed(pts) -> bool:
    """首尾接上了的线。整块板的轮廓差 0.1 mm 也算接上（DinRailBox 的侧板差 0.11）；短线（切缝）必须真的接上。"""
    if len(pts) < 3:
        return False
    d = _dist(pts[0], pts[-1])
    return d < 0.05 or (d < 0.15 and sum(_dist(a, b) for a, b in zip(pts, pts[1:])) > 100)


def _path_to_polylines(cmds) -> list[list[tuple[float, float]]]:
    polys: list[list[tuple[float, float]]] = []
    cur: list[tuple[float, float]] = []
    for c in cmds:
        op = c[0]
        if op == "M":
            if len(cur) > 1:
                polys.append(cur)
            cur = [(c[1], c[2])]
        elif op == "L":
            if not cur:
                cur = [(c[1], c[2])]
            else:
                cur.append((c[1], c[2]))
        elif op == "C":
            if not cur:
                cur = [(c[1], c[2])]
                continue
            x0, y0 = cur[-1]
            x3, y3, x1, y1, x2, y2 = c[1], c[2], c[3], c[4], c[5], c[6]
            for i in range(1, _BEZIER_STEPS + 1):
                t = i / _BEZIER_STEPS
                mt = 1 - t
                cur.append((
                    mt**3 * x0 + 3 * mt**2 * t * x1 + 3 * mt * t**2 * x2 + t**3 * x3,
                    mt**3 * y0 + 3 * mt**2 * t * y1 + 3 * mt * t**2 * y2 + t**3 * y3,
                ))
        # "T"（文字）忽略
    if len(cur) > 1:
        polys.append(cur)
    return polys


def _area(pts) -> float:
    s = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        s += x1 * y2 - x2 * y1
    return s / 2


def _ccw(pts):
    return pts if _area(pts) > 0 else list(reversed(pts))


def _cw(pts):
    return pts if _area(pts) < 0 else list(reversed(pts))


def _inside(p, poly) -> bool:
    x, y = p
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xi = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if xi > x:
                inside = not inside
    return inside


def _bbox(pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return [round(min(xs), 3), round(min(ys), 3), round(max(xs), 3), round(max(ys), 3)]


def _round_pts(pts):
    return [[round(x, 3), round(y, 3)] for x, y in pts]


# ================================================================== 组装配方
#
# 世界坐标（单位 mm）：x 向右、y 向后（前面板在 y=0）、z 向上。
# 内部空间为 [0,X]×[0,Y]×[0,H]，板材贴在内部空间外侧，厚度 t 向外。
#
# boxes 的约定（由 TypeTray 隔板孔位一致性推得）：四面墙和底板按「从盒内看」
# 绘制，顶板按「从上方看」绘制。下面每个面给出 局部 (u, v, w) → 世界 的映射，
# w ∈ [0, t] 为厚度方向（0 = 内表面，t = 外表面）。
#
#   mirror=True 表示图纸视角与「从外面看」左右相反；局部修改编辑器以「从外面看」
#   显示，导出时会把整块板翻面（见 apply_project）。

# face: (u 方向, v 方向, w 方向, 原点(用 X/Y/H 表达), mirror)
_FACES = {
    "front":  ((-1, 0, 0), (0, 0, 1), (0, -1, 0), ("X", 0, 0), True),
    "back":   ((1, 0, 0),  (0, 0, 1), (0, 1, 0),  (0, "Y", 0), True),
    "left":   ((0, 1, 0),  (0, 0, 1), (-1, 0, 0), (0, 0, 0),   True),
    "right":  ((0, -1, 0), (0, 0, 1), (1, 0, 0),  ("X", "Y", 0), True),
    "bottom": ((1, 0, 0),  (0, 1, 0), (0, 0, -1), (0, 0, 0),   True),
    "top":    ((1, 0, 0),  (0, 1, 0), (0, 0, 1),  (0, 0, "H"), False),
}

FACE_NAMES = {
    "front": "前板", "back": "后板", "left": "左侧板", "right": "右侧板",
    "bottom": "底板", "top": "顶板",
}

# 生成器标签 → 面
_LABEL_FACE = {
    "front": "front", "back": "back", "left": "left", "right": "right",
    "left side": "left", "right side": "right",
    "bottom": "bottom", "top": "top", "base": "bottom",
    "wall 1": "front", "wall 2": "right", "wall 3": "back", "wall 4": "left",
}

SUPPORTED_3D = {"ABox", "ClosedBox", "UniversalBox", "BasedBox", "TypeTray"}

# 自动装配能通过碰撞校验、但人工看过结果不对的生成器（继续平铺显示）
AUTO_DENY = {"HingeBox", "OrganPipe", "Rotary", "PirateChest",
             "Arcade", "CanStorage", "CoinDisplay", "DiceBox", "WallRack"}


def _box_dims(name: str, box: Any) -> tuple[float, float, float] | None:
    t = box.thickness
    if name == "TypeTray":
        x = sum(box.sx) + t * (len(box.sx) - 1)
        y = sum(box.sy) + t * (len(box.sy) - 1)
        return x, y, float(box.h)
    if name in ("ClosedBox", "BasedBox"):
        # 这两个生成器在 render 里用局部变量做 adjustSize，不回写 self.x
        x, y, h = box.x, box.y, box.h
        if box.outside:
            x, y, h = box.adjustSize(x), box.adjustSize(y), box.adjustSize(h)
        return x, y, h
    return float(box.x), float(box.y), float(box.h)


def _face_matrix(face: str, X: float, Y: float, H: float, offset=(0, 0, 0)) -> list[float]:
    """4×4 列主序矩阵（three.js Matrix4.fromArray 格式）."""
    u, v, w, o, _m = _FACES[face]
    sub = {"X": X, "Y": Y, "H": H}
    ox, oy, oz = (sub.get(c, c) if isinstance(c, str) else c for c in o)
    ox += offset[0]
    oy += offset[1]
    oz += offset[2]
    return [*u, 0, *v, 0, *w, 0, ox, oy, oz, 1]


def _matrix(u, v, w, origin) -> list[float]:
    return [*u, 0, *v, 0, *w, 0, *origin, 1]


def _close(a: float, b: float, tol: float = 0.01) -> bool:
    return abs(a - b) <= tol


def assemble(name: str, box: Any, parts: list[dict], joints: bool = True) -> dict:
    """给每块零件分配 id / 中文名 / 3D 矩阵。修改 parts 原地，返回汇总信息.

    顺序：5 个手写配方 → 通用自动装配（assembler.solve：自己认卡榫、自己摸索怎么拼）→ 试验算法（auto_assemble）兜底。
    配方摆好的板位置不动，通用装配只把剩下的接上去。板的 id、名字、mirror 一直按老流程给（已保存项目里的开孔 / 文字
    按 id 存），通用装配只改位置。joints=False：只要 id / 名字 / mirror（导出时用），不算通用装配。
    """
    summary = _assemble_base(name, box, parts)
    if not joints:
        return summary
    if name not in JOINT_DENY:
        import copy
        backup = [copy.copy(p) for p in parts]
        try:
            summary = _attach_by_joints(parts, summary, _pair_table().get(name), name)
        except Exception:
            for p, q in zip(parts, backup):       # 通用装配出错不能影响原来的结果
                p.clear()
                p.update(q)
    try:
        sketch_joints(parts, summary)
    except Exception:                         # 只是给「放进设计」用的附加信息，出错不影响模型
        for p in parts:
            p["sketch_joints"] = []
    return summary


# 通用装配能拼出来、但对照成品照片看过结果不对的生成器（继续平铺显示）。2027-01-01 用新算法重新看过一遍：
#   AirPurifier：大半块板没装对地方（Arcade 原来也在这里：2027-01-02 修好上游侧板图纸、改了选起点的规则后拼对了，见 tests/py/test_arcade.py）；CarbonFilter：124 块板只拼出几段散件；Rotary：55 块只拼出几段零散的条
#   Silverware：上游图纸里侧壁的插孔低了 3 mm（surroundingWall 的 extend_corners 没算 h 边的宽度），中间的隔板插不进去；SevenSegmentPattern：是一组孔的图案，不是盒子
JOINT_DENY = {"AirPurifier", "CarbonFilter", "Rotary", "Silverware", "SevenSegmentPattern"}


# 「哪边朝上」按形状猜不准的生成器：哪块板、它的图纸哪个方向朝上（x 右 / y 上 / z 图纸面），再加 True = 前后再转半圈。对照成品照片定的
STAND = {
    "DrillBox": ("front", "+y"), "DiscRack": ("part-1", "+y"), "PaintStorage": ("part-6", "+z"), "SBCMicroRack": ("part-1", "-x"),
    "SlantedTray": ("part-4", "+y"), "Console": ("part-1", "+y"), "WallSlottedHolder": ("part-2", "+z"), "PizzaShovel": ("part-1", "-z"),
    "DisplayShelf": ("part-1", "+y"), "FatBallDispenser": ("part-3", "+z"), "SpicesRack": ("part-7", "+y", True),
    "Arcade": ("part-1", "-z"), "ShutterBox": ("part-7", "-z"),
}
# 几种拼法一样卡得上、但名字已经说明是哪一种的生成器：让这两块板离得最远的那种（Z 形梁的两条边在两侧，拼成 U 形就不对了）
APART = {"ZBeam": ("part-1", "part-3")}


def _stand(name: str, real: list[dict], groups: list[list[int]], poses: dict, t: float) -> dict:
    """按 STAND 把那一件东西立正，再把几件东西重新从左到右排开。poses：{板下标: 4×4}，返回新的。"""
    import numpy as np
    import assembler
    pid, axis, *turn = STAND[name]
    k = next((i for i, p in enumerate(real) if p["id"] == pid and i in poses), None)
    if k is None:
        return poses
    out, x = {}, None
    for g in groups:
        q = {i: np.asarray(poses[i], float) for i in g if i in poses}
        if not q:
            continue
        R = np.eye(4)
        if k in q:
            R[:3, :3] = assembler._turn((1.0 if axis[0] == "+" else -1.0) * q[k][:3, "xyz".index(axis[1])], np.array([0.0, 0.0, 1.0]))
        pts = np.array([(M @ np.array([u, v, w, 1.0]))[:3] for i, M in q.items() for u, v in real[i]["outer"] for w in (0.0, t)]).T
        if k in q:
            c = R[:3, :3] @ pts
            if np.ptp(c[1]) > np.ptp(c[0]) + 1e-6:               # 长边沿 x，矮的一边朝前
                R[:3, :3] = np.array([[0.0, 1, 0], [-1, 0, 0], [0, 0, 1]]) @ R[:3, :3]
            R[:3, :3] = assembler.low_front(R[:3, :3], R[:3, :3] @ pts)[0]
            if turn:
                R[:3, :3] = np.diag([-1.0, -1.0, 1.0]) @ R[:3, :3]
        c = R[:3, :3] @ pts
        lo, hi = c.min(1), c.max(1)
        T = np.eye(4)
        T[:3, 3] = np.array([-t if x is None else x, -t, -t]) - lo
        x = T[0, 3] + hi[0] + 30.0
        out.update({i: T @ R @ M for i, M in q.items()})
    return {**poses, **out}


@functools_lru_cache(maxsize=1)
def _pair_table() -> dict:
    """Boxes 模型「哪条边配哪条边」的对照表（scripts/assembly_lab/learn_pairs.py 让每个模型换几种尺寸各拼一遍学出来的）."""
    try:
        import assembly_pairs
        return assembly_pairs.MODELS
    except Exception:
        return {}


def _is_placed(p: dict) -> bool:
    if p.get("joined") is not None:
        return bool(p["joined"])
    return bool(p.get("face") or str(p.get("id", "")).startswith("inner"))


_SOLVED: dict[str, dict | None] = {}          # 轮廓没变就不重复拼（只改名字、开孔时）


def _solve_cached(real: list[dict], t: float, hint: dict | None, seeds: dict | None, strict: float = 0.0, wide: int = 0) -> dict | None:
    import hashlib
    import numpy as np
    import assembler
    import assembly_bend
    h = hashlib.sha1(repr((t, bool(hint), strict, wide, sorted(seeds or {}))).encode())
    flex = [bool(assembler.is_flex(p) or assembly_bend.zones(p, t)) for p in real]
    for p, f in zip(real, flex):
        for r in [p["outer"], *(p.get("holes") or []), *((p.get("lines") or []) if f else [])]:
            h.update(np.asarray(r, float).round(3).tobytes() + b"|")
        h.update(repr((p.get("label"), f)).encode())
    for m in (seeds or {}).values():
        h.update(np.asarray(m, float).round(4).tobytes())
    k = h.hexdigest()
    if k not in _SOLVED:
        if len(_SOLVED) >= 24:
            _SOLVED.pop(next(iter(_SOLVED)))
        res = None
        if any(flex) and not seeds:                       # 有活铰链板：先把它弯起来套在端板上，再接别的板
            res = assembly_bend.solve(real, t, strict=strict, wide=wide)
        if res is None or len(res["poses"]) < len(real):
            flat = assembler.solve(real, t, hint=hint, seeds=seeds, strict=strict, wide=wide)      # 弯板当作没有，只拼平板
            if res is None or (flat is not None and len(flat["poses"]) > len(res["poses"])):
                res = flat
        _SOLVED[k] = res
    return _SOLVED[k]


def _bend_out(b: dict) -> dict:
    """弯板的弯法 → JSON：axis 沿哪个方向弯（图纸坐标）；s 一串横截面的位置；m 每个横截面相对整块板 pose 的 4×4（列主序），中间线性过渡。"""
    import numpy as np
    return {"axis": [round(float(x), 6) for x in b["axis"]], "s": [round(float(x), 3) for x in b["s"]],
            "m": [[round(float(x), 5) for x in np.asarray(M).T.ravel()] for M in b["m"]]}


def _bend_in(b: dict | None) -> dict | None:
    if not b or len(b.get("s") or []) < 2 or len(b["s"]) != len(b.get("m") or []):
        return None
    return {"axis": [float(x) for x in b["axis"]], "s": [float(x) for x in b["s"]], "m": [_np_matrix(m) for m in b["m"]]}


def _corners(p: dict, M, t: float):
    """摆好的板占多大地方：外框的 8 个角（弯板是每一片的角）在世界坐标里的位置 (n, 3)。"""
    import numpy as np
    bend = _bend_in(p.get("bend"))
    if bend:
        import assembly_bend
        return np.concatenate([(m @ np.array([[x, y, w, 1.0] for x, y in o for w in (0.0, t)]).T)[:3].T for o, _h, m, _hard in assembly_bend.pieces(p, M, bend, t)])
    x0, y0, x1, y1 = p["bbox"]
    return (M @ np.array([[u, v, w, 1.0] for u, v in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)) for w in (0.0, t)]).T)[:3].T


def _attach_by_joints(parts: list[dict], summary: dict, hint: dict | None = None, name: str = "") -> dict:
    import numpy as np
    t = float(summary["thickness"])
    real = [p for p in parts if p.get("label") != "校准尺" and p.get("id") != "reference"]
    recipe = bool(summary.get("assembled")) and not summary.get("auto")
    seeds = {i: _np_matrix(p["matrix"]) for i, p in enumerate(real) if _is_placed(p)} if recipe else {}
    if recipe and len(seeds) == len(real):
        return summary                          # 配方已经把板全部摆好
    mirrors = {id(p): p.get("mirror", False) for p in parts}
    res = _solve_cached(real, t, hint, seeds or None, strict=0.51)     # 生成器的板是整套的：自己的卡榫有一半以上没接上的板不算装好，留在台面上
    if res is None or (recipe and not set(res["poses"]) - set(seeds)):
        return summary
    if name in APART and not seeds and res["alts"]:
        two = [i for i, p in enumerate(real) if p["id"] in APART[name]]
        mid = {i: [(a + b) / 2 for a, b in zip(real[i]["bbox"][:2], real[i]["bbox"][2:])] + [t / 2, 1.0] for i in two}
        far = lambda q: float(np.linalg.norm(q[two[0]] @ mid[two[0]] - q[two[1]] @ mid[two[1]]))       # noqa: E731
        every = [res["poses"], *res["alts"]]
        every.sort(key=far, reverse=True)
        res = {**res, "poses": every[0], "alts": every[1:]}
    if name in STAND and not seeds:
        res = {**res, "poses": _stand(name, real, res["groups"], res["poses"], t), "alts": [_stand(name, real, res["groups"], a, t) for a in res["alts"]]}
    for i, p in enumerate(real):
        if i in seeds:
            continue
        p["joined"] = i in res["poses"]
        if p["joined"]:
            # 只改位置；mirror（开孔 / 文字按「从外面看」还是按图纸方向）保持原样，已保存项目导出的图不变
            p.update(face=None, matrix=[float(x) for x in np.asarray(res["poses"][i]).T.ravel()])
            if i in res.get("bends", {}):
                p["bend"] = _bend_out(res["bends"][i])
    placed = [p for p in real if _is_placed(p)]
    if len(placed) == 2 and len(real) >= 5 and not seeds:
        raise ValueError("一大堆板只拼上两块，看不出是什么，不如都平放着")
    floating = [p for p in parts if not _is_placed(p)]
    # 换一套独立的办法（取样点）再整体验一遍：零穿透；不过就放弃
    rep = pose_report(real, t, {}, [p["id"] for p in placed])
    for p in real:
        p.pop("_solid", None)
        p.pop("_bent", None)
    if any(v["collide"] for v in rep.values()):
        raise ValueError("通用装配的结果有穿透")
    # 包围范围：所有摆好的板的外轮廓角点
    lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
    for p in placed:
        q = _corners(p, _np_matrix(p["matrix"]), t)
        lo, hi = np.minimum(lo, q.min(0)), np.maximum(hi, q.max(0))
    if seeds and summary.get("bounds"):
        b = summary["bounds"]
        lo, hi = np.minimum(lo, b[:3]), np.maximum(hi, b[3:])
    out = dict(summary)
    if not seeds:
        out.update(assembled=True, auto=True,
                   dims=[float(hi[0] - lo[0] - 2 * t), float(hi[1] - lo[1] - 2 * t), float(hi[2] - lo[2] - 2 * t)])
    out.update(bounds=[float(x) for x in (*lo, *hi)], placed=len(placed),
               floating=len([p for p in floating if p.get("id") != "reference"]),
               joint="attach" if seeds else "full", joint_pairs=res["links"], joint_groups=len(res["groups"]),
               # 「能咬合」和「拼对」分开说：没接上的卡榫条数、卡榫接上的比例；还有几种拼法一样卡得上；是不是多种尺寸对照过的
               joint_open=res["open"], joint_fit=res["explained"], joint_known=res["hinted"],
               alts=[{real[i]["id"]: [round(float(x), 4) for x in np.asarray(M).T.ravel()] for i, M in a.items()} for a in res["alts"]])
    if not seeds:
        _name_by_place([[real[i] for i in g] for g in res["groups"]], t)
    _layout_flat(floating, start_x=float(hi[0]) + 30, z=float(lo[2]) - 0.5, prefix="extra", grid=True)
    for p in parts:
        p["mirror"] = mirrors[id(p)]
    return out


def _name_by_place(groups: list[list[dict]], t: float) -> None:
    """没有自己名字的板（「板件 3」、老算法按尺寸猜的「前板」、没翻译的英文名），按现在拼好的位置起名，装配顺序里才说得清是哪块。"""
    import numpy as np
    auto = set(FACE_NAMES.values())
    for n, g in enumerate(groups):
        mid, nz = {}, {}
        for p in g:
            M = _np_matrix(p["matrix"])
            q = _corners(p, M, t)
            mid[p["id"]] = (q.min(0) + q.max(0)) / 2 if p.get("bend") else q.mean(0)
            nz[p["id"]] = M[:3, 2]
        C = np.array(list(mid.values()))
        lo, hi = C.min(0), C.max(0)
        used: dict[str, int] = {}
        for p in sorted(g, key=lambda p: tuple(np.round(mid[p["id"]][[2, 1, 0]], 1))):
            name = str(p["name"])
            if (p.get("label") or "").strip() and name not in auto and any("一" <= c <= "鿿" for c in name):
                continue                                        # 生成器给了名字、也有中文：不动
            k = int(np.abs(nz[p["id"]]).argmax())
            c = mid[p["id"]][k]
            if p.get("bend"):
                w = "弯板"
            elif abs(nz[p["id"]][k]) < 0.98:
                w = "斜板"
            elif c < lo[k] + 1.5 * t and lo[k] + 3 * t < hi[k]:
                w = ("左侧板", "前板", "底板")[k]
            elif c > hi[k] - 1.5 * t and lo[k] + 3 * t < hi[k]:
                w = ("右侧板", "后板", "顶板")[k]
            else:
                w = ("纵隔板", "横隔板", "层板")[k]
            used[w] = used.get(w, 0) + 1
            p["name"] = w + (f" {used[w]}" if used[w] > 1 or w in ("斜板", "纵隔板", "横隔板", "层板") or (w == "弯板" and sum(bool(q.get("bend")) for q in g) > 1) else "") + (f"（第 {n + 1} 件）" if n else "")


def free_assembly(parts: list[dict], t: float, ids: list[str] | None = None, wide: int = 0) -> dict:
    """自由设计 / 导入的图纸：给一堆板，自动拼起来（assembler.solve）；拼不了时说清原因和下一步。

    返回 {"poses": {板 id: 16 位列主序矩阵}, "groups": [[id...]...], "open": 没接上的卡榫条数, "fit": 卡榫接上的比例,
          "alts": [{id: 矩阵}...] 一样卡得上的其它拼法（wide：有照片可以对照，多给几种）, "alt_costs": [各自差多少...], "left": [没拼上的板], "flex": [带活铰链的板],
          "bends": {弯板 id: 弯法（见 _bend_out）}, "pieces": {弯板 id: [弯好以后的一片片小平板]}（wide：照片比对用）,
          "thickness": {"now", "maybe", "placed"}（图纸像是按别的板厚画的）, "reason": 一块都拼不了时的原因}。
    """
    import numpy as np
    import assembler
    import assembly_bend
    sel = [p for p in parts if p.get("id") != "reference" and (ids is None or p["id"] in ids)]
    out: dict[str, Any] = {"poses": {}, "groups": [], "open": 0, "fit": 0.0, "alts": [], "alt_costs": [], "left": [p["id"] for p in sel], "thickness": None, "reason": None, "bends": {}, "pieces": {},
                           "flex": [p["id"] for p in sel if assembler.is_flex(p) or assembly_bend.zones(p, t)]}
    flat = lambda M: [round(float(x), 4) for x in np.asarray(M).T.ravel()]      # noqa: E731
    # 有弯板的图纸：剩下的平板常常只靠弯板连在一起，硬拼会把顶板和底板直接插成 L 形，所以要求严一点
    res = _solve_cached(sel, t, None, None, strict=0.51 if out["flex"] else 0.0, wide=wide) if len(sel) >= 2 else None
    if res is not None and res["explained"] >= (0.2 if len(sel) <= 3 else 0.3):      # 只画了几块、别的还没画时，自己的卡榫本来就有不少空着
        out.update(poses={sel[i]["id"]: flat(M) for i, M in res["poses"].items()}, groups=[[sel[i]["id"] for i in g] for g in res["groups"]],
                   open=res["open"], fit=res["explained"], alts=[{sel[i]["id"]: flat(M) for i, M in a.items()} for a in res["alts"]], alt_costs=[round(c, 2) for c in res["alt_costs"]],
                   left=[p["id"] for i, p in enumerate(sel) if i not in res["poses"]], bends={sel[i]["id"]: _bend_out(b) for i, b in res.get("bends", {}).items()})
        if wide and out["bends"]:
            out["pieces"] = {sel[i]["id"]: [{"outer": o, "holes": h, "m": flat(m)} for o, h, m, _hard in assembly_bend.pieces(sel[i], np.eye(4), b, t)] for i, b in res["bends"].items()}
    got = len(out["poses"]) * out["fit"]
    if got < 0.7 * len(sel) and len(sel) >= 2:
        # 拼不上或者只拼上一小半：看看图纸是不是按别的板厚画的
        other = assembler.find_thickness(sel)
        if other and abs(other[0] - t) > max(0.25, 0.08 * t) and len(other[1]["poses"]) * other[1]["explained"] > 1.3 * got + 1:
            out["thickness"] = {"now": t, "maybe": round(other[0], 1), "placed": len(other[1]["poses"])}
    if not out["poses"]:
        if len(sel) < 2:
            out["reason"] = "画板上只有一块板，不用拼。可以直接去「③ 加工作业」"
        elif out["thickness"]:
            out["reason"] = (f"这套图纸的卡榫像是按 {out['thickness']['maybe']:g} mm 的板画的，现在材料厚度设的是 {t:g} mm。"
                             f"把左侧「材料厚度」改成 {out['thickness']['maybe']:g}，再点一次自动拼装")
        elif len(out["flex"]) == len(sel):
            out["reason"] = "这几块板都带活铰链（密集的平行切缝），没有端板（带圆角的顶板、底板、侧板）可以贴着弯，不知道要弯成什么样。可以直接去「③ 加工作业」"
        elif out["flex"]:
            out["reason"] = f"有 {len(out['flex'])} 块板带活铰链，没找到它贴着哪块板的圆角弯（要有卡榫和圆角都对得上的端板）；其余的板之间也没有能对上的卡榫。可以直接去「③ 加工作业」"
        else:
            out["reason"] = "这几块板上没找到能互相对上的卡榫（榫头、插孔、半槽）。齿轮、挂牌这类平面件不用拼，可以直接去「③ 加工作业」；想拼起来就用「🛠 手动摆放」"
    return out


def assembly_steps(parts: list[dict], t: float, poses: dict[str, list[float]], ids: list[str] | None = None, bends: dict | None = None) -> dict:
    """装配顺序（assembly_path.plan）：先放哪块、后面每块从哪个方向装进去。没和别的板挨着的板不算在内。"""
    import assembly_path
    sel = [p for p in parts if p.get("id") != "reference" and (ids is None or p["id"] in ids)]
    bent = {i: _bend_in((bends or {}).get(p["id"]) or p.get("bend")) for i, p in enumerate(sel)}
    bent = {i: b for i, b in bent.items() if b}
    res = assembly_path.plan(sel, t, {i: _np_matrix(poses.get(p["id"]) or p["matrix"]) for i, p in enumerate(sel)}, bent)
    name = lambda q: "、".join(str(sel[i].get("name") or "板件") for i in q)       # noqa: E731
    steps = []
    for s in res["steps"]:
        curl = len(s["parts"]) == 1 and s["parts"][0] in bent
        if s["dir"] is None:
            text = f"先放「{name(s['parts'])}」" + ("，弯成图上的样子" if curl else "")
        else:
            way = assembly_path.direction_name(s["dir"])
            text = f"「{name(s['parts'])}」" + (f"弯起来，{way}套上去" if curl else f"{'拼好以后整体' if len(s['parts']) > 1 else ''}{way}装进去")
        steps.append({"parts": [sel[i]["id"] for i in s["parts"]], "dir": s["dir"], "dist": s["dist"], "text": text, "group": s["group"]})
    return {"steps": steps, "stuck": [sel[i]["id"] for i in res["stuck"]], "groups": res["groups"]}


def _assemble_base(name: str, box: Any, parts: list[dict]) -> dict:
    t = float(box.thickness)
    late = [p for p in parts if p.get("late")]
    if late:
        # 以前因为轮廓差 0.1 mm 没认出来的板：不参与起 id，别的板的 id（已保存项目里的开孔按它存）才不会变
        rest = [p for p in parts if not p.get("late")]
        out = _assemble_base(name, box, rest)
        x = max((p["matrix"][12] + max(p["bbox"][2], p["bbox"][3]) for p in rest), default=0.0)
        _layout_flat(late, start_x=x + 30, z=-t - 0.5 if out["assembled"] else 0, prefix="extra" if out["assembled"] else "part", grid=True)
        return out
    dims = _box_dims(name, box) if name in SUPPORTED_3D else None
    assembled = dims is not None
    used: set[str] = set()
    floating: list[dict] = []

    if assembled:
        X, Y, H = dims
        inner_x = inner_y = 0
        xs = ys = []
        if name == "TypeTray":
            xs = [sum(box.sx[:i + 1]) + i * t for i in range(len(box.sx) - 1)]
            ys = [sum(box.sy[:i + 1]) + i * t for i in range(len(box.sy) - 1)]
        for p in parts:
            face = None
            label = (p.get("label") or "").strip().lower()
            if p["kind"] == "rect":
                if label.startswith("inner x") and name == "TypeTray" and inner_x < len(ys):
                    yy = ys[inner_x]
                    inner_x += 1
                    p.update(id=f"inner-x-{inner_x}", name=f"横隔板 {inner_x}", face=None,
                             mirror=False, matrix=_matrix((1, 0, 0), (0, 0, 1), (0, 1, 0), (0, yy, 0)))
                    continue
                if label.startswith("inner y") and name == "TypeTray" and inner_y < len(xs):
                    xx = xs[inner_y]
                    inner_y += 1
                    p.update(id=f"inner-y-{inner_y}", name=f"纵隔板 {inner_y}", face=None,
                             mirror=False, matrix=_matrix((0, 1, 0), (0, 0, 1), (1, 0, 0), (xx, 0, 0)))
                    continue
                cand = _LABEL_FACE.get(label)
                if cand and cand not in used:
                    face = cand
                elif not label or label in ("wall", ""):
                    face = _face_by_shape(p, X, Y, H, used)
            if face:
                used.add(face)
                p.update(id=face, name=FACE_NAMES[face], face=face,
                         mirror=_FACES[face][4],
                         matrix=_face_matrix(face, X, Y, H))
            else:
                floating.append(p)
        _layout_flat(floating, start_x=X + 30 + t, z=-t - 0.5, prefix="extra", grid=True)
        bounds = [-t, -t, -t, X + t, Y + t, H + t]
    else:
        auto = None
        if name not in AUTO_DENY:
            try:
                auto = auto_assemble(parts, t)
            except Exception:
                auto = None
        if auto is not None:
            return auto
        for p in parts:
            for k in ("id", "name", "face", "mirror", "matrix"):
                p.pop(k, None)
        _layout_flat(parts, start_x=0, z=0, prefix="part", grid=True)
        X = Y = H = 0.0
        bounds = None
    return {"assembled": assembled, "dims": [X, Y, H] if assembled else None,
            "thickness": t, "bounds": bounds}


def _face_by_shape(p: dict, X, Y, H, used) -> str | None:
    """无标签时按边类型 + 尺寸判断面。
    四边同型（ffff / hhhh）→ 底/顶板；侧边 F（卡榫凸出）→ 前/后；侧边 f → 左/右。"""
    w, h, e = p["w"], p["h"], p.get("edges") or "????"
    if len(e) == 4 and e[0] == e[1] == e[2] == e[3] and e[0] != "?":
        order = ["bottom", "top"]
    elif e[1:2] == "F" and e[3:4] == "F":
        order = ["front", "back"]
    elif e[1:2] == "f" and e[3:4] == "f":
        order = ["left", "right"]
    else:
        order = ["front", "back", "left", "right", "bottom", "top"]
    size = {"front": (X, H), "back": (X, H), "left": (Y, H), "right": (Y, H),
            "bottom": (X, Y), "top": (X, Y)}
    for face in order:
        a, b = size[face]
        if face not in used and _close(w, a) and _close(h, b):
            return face
    return None


def _layout_flat(parts: list[dict], start_x: float, z: float, prefix: str, grid: bool = False) -> None:
    """把零件平铺在地面（z 平面）上，图纸朝上."""
    if not parts:
        return
    gap = 10.0
    if grid:
        total = sum((p["bbox"][2] - p["bbox"][0] + gap) * (p["bbox"][3] - p["bbox"][1] + gap) for p in parts)
        row_w = max(math.sqrt(total) * 1.3, max(p["bbox"][2] - p["bbox"][0] for p in parts))
    else:
        row_w = float("inf")
    x, y, row_h = start_x, 0.0, 0.0
    n = 0
    for p in parts:
        if p.get("label") != "校准尺":
            n += 1
        bx0, by0, bx1, by1 = p["bbox"]
        pw, ph = bx1 - bx0, by1 - by0
        if grid and x > start_x and x + pw > start_x + row_w:
            x, y, row_h = start_x, y + row_h + gap, 0.0
        if p.get("label") == "校准尺":
            p.setdefault("id", "reference")
        p.setdefault("id", f"{prefix}-{p['seq'] + 1}" + (f"-{p['split']}" if p.get("split") else ""))
        p.setdefault("name", _part_name(p, n))
        p.update(face=None, mirror=False,
                 matrix=_matrix((1, 0, 0), (0, 1, 0), (0, 0, 1), (x - bx0, y - by0, z)))
        x += pw + gap
        row_h = max(row_h, ph)


def _part_name(p: dict, n: int) -> str:
    label = (p.get("label") or "").strip()
    if label:
        try:
            import backend  # 延迟导入，避免循环
            return backend.tr(label)
        except Exception:
            return label
    return f"板件 {n}"


# ================================================================== 局部修改
#
# 编辑（edit）坐标系：「从外面看」这块板，原点 = 内部矩形左下角，单位 mm，y 向上。
#   {"id", "type": "circle"|"rect"|"rrect"|"text", "x", "y"（中心）,
#    "w", "h", "d"（圆直径）, "r"（圆角半径）, "angle"（度）,
#    "mode": "cut"|"engrave", "text", "size"（字高 mm）, "font"（字体 id）}
#
# 项目（project）：{"disabled": [part id...], "edits": {part id: [edit...]}}

_CIRCLE_SEGMENTS = 72


def _rot(pts, cx, cy, angle_deg):
    if not angle_deg:
        return pts
    a = math.radians(angle_deg)
    ca, sa = math.cos(a), math.sin(a)
    return [(cx + (x - cx) * ca - (y - cy) * sa, cy + (x - cx) * sa + (y - cy) * ca) for x, y in pts]


def _rounded_rect(cx, cy, w, h, r):
    r = max(0.0, min(r, w / 2, h / 2))
    if r <= 1e-6:
        return [(cx - w / 2, cy - h / 2), (cx + w / 2, cy - h / 2),
                (cx + w / 2, cy + h / 2), (cx - w / 2, cy + h / 2)]
    pts = []
    steps = 12
    corners = [(cx + w / 2 - r, cy - h / 2 + r, -90), (cx + w / 2 - r, cy + h / 2 - r, 0),
               (cx - w / 2 + r, cy + h / 2 - r, 90), (cx - w / 2 + r, cy - h / 2 + r, 180)]
    for ox, oy, start in corners:
        for i in range(steps + 1):
            a = math.radians(start + 90 * i / steps)
            pts.append((ox + r * math.cos(a), oy + r * math.sin(a)))
    return pts


def edit_polygons(edit: dict, burn: float = 0.0) -> tuple[list[list[tuple[float, float]]], list[str]]:
    """返回 (闭合多边形列表, 缺字列表)。切割孔按 burn（激光补偿）向内收."""
    typ = edit.get("type")
    cx, cy = float(edit.get("x", 0)), float(edit.get("y", 0))
    ang = float(edit.get("angle", 0) or 0)
    cut = edit.get("mode", "cut") == "cut"
    b = burn if cut else 0.0
    if typ == "circle":
        r = max(0.05, float(edit.get("d", 10)) / 2 - b)
        pts = [(cx + r * math.cos(2 * math.pi * i / _CIRCLE_SEGMENTS),
                cy + r * math.sin(2 * math.pi * i / _CIRCLE_SEGMENTS)) for i in range(_CIRCLE_SEGMENTS)]
        return [pts], []
    if typ in ("rect", "rrect"):
        w = max(0.1, float(edit.get("w", 20)) - 2 * b)
        h = max(0.1, float(edit.get("h", 10)) - 2 * b)
        r = float(edit.get("r", 3)) - b if typ == "rrect" else 0.0
        return [_rot(_rounded_rect(cx, cy, w, h, r), cx, cy, ang)], []
    if typ == "text":
        polys, missing = text_polygons(str(edit.get("text", "")), edit.get("font") or "",
                                       float(edit.get("size", 10)))
        polys = [[(cx + x, cy + y) for x, y in p] for p in polys]
        return [_rot(p, cx, cy, ang) for p in polys], missing
    return [], []


# ------------------------------------------------------------------ 字体

def _font_candidates() -> list[tuple[str, str, int]]:
    """(显示名, 路径, ttc 序号)。只列出存在的文件."""
    import os
    import sys
    c: list[tuple[str, str, int]] = []
    if sys.platform == "win32":
        root = os.path.join(os.environ.get("WINDIR", r"C:\\Windows"), "Fonts")
        c += [("微软雅黑", os.path.join(root, "msyh.ttc"), 0),
              ("微软雅黑 粗体", os.path.join(root, "msyhbd.ttc"), 0),
              ("黑体", os.path.join(root, "simhei.ttf"), 0),
              ("宋体", os.path.join(root, "simsun.ttc"), 0),
              ("楷体", os.path.join(root, "simkai.ttf"), 0),
              ("仿宋", os.path.join(root, "simfang.ttf"), 0)]
    elif sys.platform == "darwin":
        for root in ("/System/Library/Fonts", "/Library/Fonts", "/System/Library/Fonts/Supplemental"):
            c += [("苹方", os.path.join(root, "PingFang.ttc"), 0),
                  ("华文黑体", os.path.join(root, "STHeiti Medium.ttc"), 0),
                  ("华文细黑", os.path.join(root, "STHeiti Light.ttc"), 0),
                  ("冬青黑体", os.path.join(root, "Hiragino Sans GB.ttc"), 0),
                  ("宋体-简", os.path.join(root, "Songti.ttc"), 0)]
    else:
        for root in ("/usr/share/fonts/opentype/noto", "/usr/share/fonts/noto-cjk",
                     "/usr/share/fonts/google-noto-cjk"):
            c += [("思源黑体", os.path.join(root, "NotoSansCJK-Regular.ttc"), 2),
                  ("思源黑体 粗体", os.path.join(root, "NotoSansCJK-Bold.ttc"), 2),
                  ("思源宋体", os.path.join(root, "NotoSerifCJK-Regular.ttc"), 2)]
        c.append(("Droid Sans Fallback", "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf", 0))
    # 用户自带字体：项目 fonts/ 目录
    here = os.path.dirname(os.path.abspath(__file__))
    user_dir = os.path.join(getattr(sys, "_MEIPASS", here), "fonts")
    if os.path.isdir(user_dir):
        for fn in sorted(os.listdir(user_dir)):
            if fn.lower().endswith((".ttf", ".otf", ".ttc")):
                c.append((os.path.splitext(fn)[0], os.path.join(user_dir, fn), 0))
    seen, out = set(), []
    for name, path, idx in c:
        if path not in seen and os.path.isfile(path):
            seen.add(path)
            out.append((name, path, idx))
    return out


def list_fonts() -> list[dict]:
    return [{"id": f"{path}#{idx}", "name": name} for name, path, idx in _font_candidates()]


_FONT_CACHE: dict[str, Any] = {}


def _load_font(font_id: str):
    from fontTools.ttLib import TTFont
    if not font_id:
        cands = _font_candidates()
        if not cands:
            raise ValueError("找不到可用的中文字体")
        font_id = f"{cands[0][1]}#{cands[0][2]}"
    if font_id not in _FONT_CACHE:
        path, _, idx = font_id.rpartition("#")
        if not path:
            path, idx = font_id, "0"
        import os
        if not os.path.isfile(path):
            # 项目文件来自别的电脑：字体不存在时用本机第一个中文字体
            cands = _font_candidates()
            if not cands:
                raise ValueError("找不到可用的中文字体")
            path, idx = cands[0][1], str(cands[0][2])
        font = TTFont(path, fontNumber=int(idx or 0), lazy=True)
        _FONT_CACHE[font_id] = font
    return _FONT_CACHE[font_id]


class _FlattenPen:
    """fontTools pen：把字形轮廓展平成多边形."""

    def __init__(self, glyph_set, steps: int = 6):
        from fontTools.pens.basePen import BasePen

        outer = self

        class _P(BasePen):
            def _moveTo(self, pt):
                outer._start(pt)

            def _lineTo(self, pt):
                outer.cur.append(pt)

            def _curveToOne(self, p1, p2, p3):
                p0 = outer.cur[-1]
                for i in range(1, steps + 1):
                    t = i / steps
                    mt = 1 - t
                    outer.cur.append((
                        mt**3 * p0[0] + 3 * mt**2 * t * p1[0] + 3 * mt * t**2 * p2[0] + t**3 * p3[0],
                        mt**3 * p0[1] + 3 * mt**2 * t * p1[1] + 3 * mt * t**2 * p2[1] + t**3 * p3[1]))

            def _qCurveToOne(self, p1, p2):
                p0 = outer.cur[-1]
                for i in range(1, steps + 1):
                    t = i / steps
                    mt = 1 - t
                    outer.cur.append((mt**2 * p0[0] + 2 * mt * t * p1[0] + t**2 * p2[0],
                                      mt**2 * p0[1] + 2 * mt * t * p1[1] + t**2 * p2[1]))

            def _closePath(self):
                outer._finish()

            def _endPath(self):
                outer._finish()

        self.pen = _P(glyph_set)
        self.cur: list = []
        self.polys: list = []

    def _start(self, pt):
        self._finish()
        self.cur = [pt]

    def _finish(self):
        if len(self.cur) > 2:
            self.polys.append(self.cur)
        self.cur = []


@functools_lru_cache(maxsize=256)
def _text_polygons_cached(text: str, font_id: str, size: float):
    font = _load_font(font_id)
    cmap = font.getBestCmap() or {}
    gs = font.getGlyphSet()
    upm = font["head"].unitsPerEm
    hhea = font["hhea"]
    scale = size / upm
    polys, missing = [], []
    x = 0.0
    for ch in text:
        gname = cmap.get(ord(ch))
        if gname is None:
            if not ch.isspace():
                missing.append(ch)
            x += upm * 0.5
            continue
        g = gs[gname]
        pen = _FlattenPen(gs)
        g.draw(pen.pen)
        pen._finish()
        for poly in pen.polys:
            polys.append([(x + px, py) for px, py in poly])
        x += g.width
    # 水平居中；垂直以 (ascent + descent) / 2 居中
    mid_y = (hhea.ascent + hhea.descent) / 2
    out = [tuple((round((px - x / 2) * scale, 3), round((py - mid_y) * scale, 3)) for px, py in p)
           for p in polys]
    return tuple(out), tuple(missing)


def text_polygons(text: str, font_id: str, size: float):
    if not text.strip():
        return [], []
    polys, missing = _text_polygons_cached(text, font_id or "", round(size, 3))
    return [list(p) for p in polys], list(missing)


# ================================================================== 导出注入

def apply_project(name: str, box: Any, rec: Recorder, project: dict | None) -> list[str]:
    """把局部修改画进 boxes 的零件里，并移除禁用的零件。在 render() 之后、close() 之前调用。
    返回提示信息（如缺字）."""
    notes: list[str] = []
    if not project:
        return notes
    disabled = set(project.get("disabled") or [])
    edits = project.get("edits") or {}
    sketches = {k: v for k, v in (project.get("sketches") or {}).items() if v and v.get("items")}
    if not disabled and not any(edits.values()) and not sketches:
        return notes

    parts = rec.extract()
    assemble(name, box, parts, joints=False)   # 导出只用到 id 和 mirror，和按边配对无关
    by_index = {p["index"]: p for p in parts}
    surface = box.surface
    ctx = box.ctx
    burn = float(getattr(box, "burn", 0) or 0)
    from boxes.Color import Color

    to_remove = []
    last_p = surface._p
    for idx, part in enumerate(surface.parts):
        meta = by_index.get(idx)
        if meta is None:
            continue
        if meta["id"] in disabled:
            to_remove.append(part)
            continue
        sketch = sketches.get(meta["id"])
        part_edits = [] if sketch else [e for e in edits.get(meta["id"], []) if e]
        if not part_edits and not sketch:
            continue
        info = rec.info_for(part)
        m = info.matrix if info is not None else Affine.identity()
        if meta.get("mirror"):
            # 整块板翻面：图纸视角变成「从外面看」，组装时雕刻面朝外
            flip = m * Affine.translation(meta["w"], 0) * Affine.scale(-1, 1) * ~m
            for path in part.pathes:
                path.transform(1, flip)
        if sketch:
            # 二维草图替换整块板的切割 / 雕刻内容（保留红色标注文字）
            part.pathes = [pa for pa in part.pathes
                           if _close_rgb(tuple(float(c) for c in pa.params.get("rgb", (0, 0, 0))), _ANNOTATION_RGB)]
        surface._p = part
        ctx.save()
        ctx._m = m
        ctx._xy = (0, 0)
        ctx._mxy = m * (0, 0)
        if sketch:
            import sketch2d
            sketch2d.draw(box, sketch, burn)
        for e in part_edits:
            polys, missing = edit_polygons(e, burn)
            if missing:
                notes.append(f"{meta['name']}：字体缺少「{''.join(missing)}」")
            color = Color.INNER_CUT if e.get("mode", "cut") == "cut" else Color.ETCHING
            box.set_source_color(color)
            for poly in polys:
                ctx.move_to(*poly[0])
                for pt in poly[1:]:
                    ctx.line_to(*pt)
                ctx.line_to(*poly[0])
                ctx.stroke()
        box.set_source_color(Color.BLACK)
        ctx.restore()
    surface._p = last_p
    for part in to_remove:
        surface.parts.remove(part)
    return notes


# ================================================================== 自动装配（试验）
#
# 没写配方的生成器：按 rectangularWall 板的尺寸推断盒子内部尺寸 X/Y/H，
# 逐块板尝试放到 6 个面（含旋转 90° / 翻面），在每块板的卡榫区域密集取样，
# 检查与已放置的板「不穿透、有接触」。全部通过且连通才认为装配成功。

_FACE_DIMS = {"front": ("X", "H"), "back": ("X", "H"), "left": ("Y", "H"),
              "right": ("Y", "H"), "bottom": ("X", "Y"), "top": ("X", "Y")}


def _np_matrix(cols16):
    import numpy as np
    return np.array(cols16, dtype=float).reshape(4, 4).T   # 列主序 → 行主序


def _variants(pw, ph, fu, fv):
    """板（宽 pw、高 ph）放到面（u 长 fu、v 长 fv）上的局部变换候选：(4×4, flip)."""
    import numpy as np
    out = []
    if _close(pw, fu) and _close(ph, fv):
        out.append((np.eye(4), False))
        # 翻面：绕 v 轴转 180°（u → W-u, w → t-w）在调用处补 t
        out.append((np.array([[-1, 0, 0, pw], [0, 1, 0, 0], [0, 0, -1, 0], [0, 0, 0, 1]], float), True))
    if _close(pw, fv) and _close(ph, fu):
        out.append((np.array([[0, 1, 0, 0], [-1, 0, 0, pw], [0, 0, 1, 0], [0, 0, 0, 1]], float), False))
        out.append((np.array([[0, -1, 0, ph], [1, 0, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]], float), False))
    return out


class _Solid:
    """一块板的碰撞检测数据."""

    def __init__(self, p: dict, t: float):
        import numpy as np
        import shapely
        from shapely.geometry import Polygon
        self.p = p
        self.t = t
        poly = Polygon(p["outer"], [h for h in p["holes"] if len(h) >= 3])
        if not poly.is_valid:
            poly = poly.buffer(0)
        self.poly = poly
        self.shrunk = poly.buffer(-0.08)
        self.grown = poly.buffer(1.05)              # 取样点隔 1 mm：榫头正好插在孔里时，最近的取样点离孔边也可能差 1 mm
        # 只在卡榫可能出现的边缘带取样
        band = poly.difference(poly.buffer(-1.6 * t))
        x0, y0, x1, y1 = poly.bounds
        step = max(0.5, min(1.0, t / 3))
        xs = np.arange(x0 + step / 2, x1, step)
        ys = np.arange(y0 + step / 2, y1, step)
        gx, gy = np.meshgrid(xs, ys)
        gx, gy = gx.ravel(), gy.ravel()
        keep = shapely.contains_xy(band, gx, gy)
        gx, gy = gx[keep], gy[keep]
        if len(gx) > 8000:
            idx = np.random.default_rng(0).choice(len(gx), 8000, replace=False)
            gx, gy = gx[idx], gy[idx]
        self.local = np.stack([gx, gy, np.full_like(gx, t / 2), np.ones_like(gx)])
        self.M = None
        self.Minv = None
        self.world = None

    def place(self, M):
        import numpy as np
        self.M = M
        self.Minv = np.linalg.inv(M)
        self.world = M @ self.local

    def hits(self, other: "_Solid"):
        """(穿透点数, 接触点数)：self 的取样点落在 other 实体里 / 贴着 other.

        两块板不是垂直 / 平行的（多边形盒、斜顶）：激光切出来的边是直上直下的，斜着拼时角上总会叠进去零点几毫米，只算叠得深的。"""
        import shapely
        c = abs(float(self.M[:3, 2] @ other.M[:3, 2]))
        deep = 0.3 * other.t if 0.05 < c < 0.998 else 0.0
        q = other.Minv @ self.world
        u, v, w = q[0], q[1], q[2]
        t = other.t
        inside_w = (w > 0.03 * t + deep) & (w < 0.97 * t - deep)
        near_w = (w > -0.6) & (w < t + 0.6)
        if not near_w.any():
            return 0, 0
        sel = near_w
        col = 0
        if (inside_w & sel).any():
            m = inside_w
            col = int(shapely.contains_xy(other.poly.buffer(-0.08 - deep) if deep else other.shrunk, u[m], v[m]).sum())
        con = int(shapely.contains_xy(other.grown, u[sel], v[sel]).sum())
        return col, con


def _infer_dims(rect_parts):
    import itertools
    vals = sorted({round(v, 3) for p in rect_parts for v in (p["w"], p["h"])})
    if len(vals) > 18:
        return []
    cands = []
    for X, Y, H in itertools.product(vals, repeat=3):
        n = {"xh": 0, "yh": 0, "xy": 0}
        for p in rect_parts:
            dims = {(round(p["w"], 3), round(p["h"], 3)), (round(p["h"], 3), round(p["w"], 3))}
            if (X, H) in dims:
                n["xh"] += 1
            elif (Y, H) in dims:
                n["yh"] += 1
            elif (X, Y) in dims:
                n["xy"] += 1
        if n["xh"] and n["yh"] and n["xh"] + n["yh"] + n["xy"] >= 4:
            score = min(n["xh"], 2) + min(n["yh"], 2) + min(n["xy"], 2)
            cands.append((score, X * Y * H, (X, Y, H)))
    cands.sort(reverse=True)
    return [c[2] for c in cands[:8]]


def self_place(p, placed, used, contacts, solids, sub, X, Y, H, t) -> bool:
    """把一块板放到最合适的面上；成功返回 True."""
    s = solids[id(p)]
    best = None
    for face, (a, b) in _FACE_DIMS.items():
        if face in used:
            continue
        fu, fv = sub[a], sub[b]
        F = _np_matrix(_face_matrix(face, X, Y, H))
        for L, flip in _variants(p["w"], p["h"], fu, fv):
            if flip:
                L = L.copy()
                L[2, 3] = t
            s.place(F @ L)
            col = con = 0
            touching = set()
            for q, _f, qs, _m in placed:
                c1, n1 = s.hits(qs)
                c2, n2 = qs.hits(s)
                col += c1 + c2
                if n1 + n2 > 8:
                    touching.add(id(q))
                con += n1 + n2
            if col > 0:
                continue
            if placed and not touching:
                continue
            key = (len(touching), con)
            if best is None or key > best[0]:
                best = (key, face, F @ L, flip, touching)
        if best is not None and not placed:
            break   # 第一块板：任意一个合法面即可
    if best is None:
        return False
    _k, face, M, flip, touching = best
    s.place(M)
    used.add(face)
    placed.append((p, face, s, flip))
    contacts[id(p)] = set(touching)
    for q in touching:
        contacts.setdefault(q, set()).add(id(p))
    return True


def auto_assemble(parts: list[dict], t: float) -> dict | None:
    """尝试自动装配；成功时给 parts 写入 id/name/face/mirror/matrix 并返回汇总，失败返回 None."""
    import numpy as np
    rect = [p for p in parts if p["kind"] == "rect" and p.get("label") != "校准尺"
            and p["w"] > t and p["h"] > t]
    if len(rect) < 4 or len(rect) > 40:
        return None
    solids = {id(p): _Solid(p, t) for p in rect}
    best_result = None
    for X, Y, H in _infer_dims(rect):
        sub = {"X": X, "Y": Y, "H": H}
        placed: list[tuple[dict, str, _Solid, bool]] = []
        used: set[str] = set()
        contacts: dict[int, set[int]] = {}
        # 大板先放（底板 / 侧板作为基准）；放不上的（如还没有相邻板）下一轮再试
        pending = sorted(rect, key=lambda q: -q["w"] * q["h"])
        progress = True
        while progress and pending:
            progress = False
            for p in list(pending):
                if self_place(p, placed, used, contacts, solids, sub, X, Y, H, t):
                    pending.remove(p)
                    progress = True
        if len(placed) < 4 or len({f for _p, f, _s, _m in placed} & {"front", "back", "left", "right"}) < 2:
            continue
        # 连通性
        start = id(placed[0][0])
        seen, stack = {start}, [start]
        while stack:
            for nb in contacts.get(stack.pop(), ()):
                if nb not in seen:
                    seen.add(nb)
                    stack.append(nb)
        if len(seen) != len(placed):
            continue
        score = (len(placed), X * Y * H)
        if best_result is None or score > best_result[0]:
            best_result = (score, (X, Y, H), [(p, f, s.M.copy(), m) for p, f, s, m in placed])
    if best_result is None:
        return None
    _score, (X, Y, H), placed_list = best_result
    # 四面墙只缺一面时，整体绕 z 轴转，让开口朝前（面向观察者）
    walls = ["front", "right", "back", "left"]          # 绕 z 轴 +90° 时 front→right→back→left
    used_walls = {f for _p, f, _M, _m in placed_list if f in walls}
    missing = [w for w in walls if w not in used_walls]
    if len(missing) == 1 and missing[0] != "front":
        k = (4 - walls.index(missing[0])) % 4             # 转 k 次后缺的那面变成 front
        ang = math.pi / 2 * k
        c, sn = round(math.cos(ang)), round(math.sin(ang))
        Rz = np.array([[c, -sn, 0, 0], [sn, c, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]], float)
        corners = np.array([[0, 0, 0, 1], [X, 0, 0, 1], [0, Y, 0, 1], [X, Y, 0, 1]], float).T
        rc = Rz @ corners
        Rz[0, 3], Rz[1, 3] = -rc[0].min(), -rc[1].min()
        rename = {w: walls[(i + k) % 4] for i, w in enumerate(walls)}
        placed_list = [(p, rename.get(f, f), Rz @ M, m) for p, f, M, m in placed_list]
        if k % 2:
            X, Y = Y, X
    for p, face, M, flip in placed_list:
        solids[id(p)].place(M)
    placed = [(p, f, solids[id(p)], m) for p, f, M, m in placed_list]
    floating = []
    placed_ids = {id(p) for p, *_ in placed}
    for p, face, s, flip in placed:
        m = s.M
        p.update(id=face, name=FACE_NAMES[face], face=face,
                 mirror=_FACES[face][4] != flip,
                 matrix=[float(x) for x in m.T.ravel()])
    for p in parts:
        if id(p) not in placed_ids:
            floating.append(p)
    _layout_flat(floating, start_x=X + 30 + t, z=-t - 0.5, prefix="extra", grid=True)
    return {"assembled": True, "auto": True, "dims": [X, Y, H], "thickness": t,
            "bounds": [-t, -t, -t, X + t, Y + t, H + t],
            "placed": len(placed), "floating": len(floating)}


def check_collisions(parts: list[dict], t: float) -> int:
    """（调试用）已摆好的板两两穿透点数总和."""
    import numpy as np
    sol = []
    for p in parts:
        if _is_placed(p):
            s = _Solid(p, t)
            s.place(np.array(p["matrix"], float).reshape(4, 4).T)
            sol.append(s)
    total = 0
    for i in range(len(sol)):
        for j in range(len(sol)):
            if i != j:
                total += sol[i].hits(sol[j])[0]
    return total



# ================================================================== 手动摆放校验

def parts_with_sketches(parts: list[dict], sketches: dict | None) -> list[dict]:
    """把二维草图的轮廓换进零件几何（名义坐标），供碰撞检查用。碰撞数据按草图内容缓存."""
    if not sketches:
        return parts
    import json
    import sketch2d
    out = []
    for p in parts:
        sk = sketches.get(p.get("id"))
        if not sk or not sk.get("items"):
            out.append(p)
            continue
        key = json.dumps(sk, sort_keys=True)
        cache = p.setdefault("_sketch_cache", {})
        q = cache.get(key)
        if q is None:
            g = sketch2d.geometry_3d(sk)
            if g is None:
                out.append(p)
                continue
            f = (lambda pts: [(p["w"] - x, y) for x, y in pts]) if p.get("mirror") else (lambda pts: pts)
            q = {k: v for k, v in p.items() if not k.startswith("_")}
            q["outer"] = f(g["outer"])
            q["holes"] = [f(h) for h in g["holes"]]
            cache.clear()
            cache[key] = q
        out.append(q)
    return out


def _solids_of(p: dict, t: float, bend: dict | None):
    """这块板的碰撞检测数据：[(_Solid, 相对整块板的位置)]。平板一片；弯板每个硬段一片——弯的地方按圆弧算出来的，不逐点查。"""
    import numpy as np
    if not bend:
        if p.get("_solid") is None:
            p["_solid"] = _Solid(p, t)
        return [(p["_solid"], np.eye(4))]
    key = repr((bend["axis"], bend["s"], bend["m"]))
    if (p.get("_bent") or (None,))[0] != key:
        import assembly_bend
        ps = assembly_bend.pieces(p, np.eye(4), _bend_in(bend), t)
        p["_bent"] = (key, [(_Solid({"outer": o, "holes": h}, t), m) for o, h, m, hard in ps if hard])
    return p["_bent"][1]


def pose_report(parts: list[dict], t: float, poses: dict[str, list[float]],
                ids: list[str] | None = None, bends: dict | None = None) -> dict:
    """按给定（或默认）矩阵摆放板件，返回每块板的穿透 / 接触对象.

    poses: {part id: 16 位列主序矩阵}，没给的用 part["matrix"]。bends: {part id: 弯板的弯法}，没给的用 part["bend"]。
    ids:   参与检测的板（前端只传启用的），None 表示全部（校准尺除外）。
    """
    import numpy as np
    sel = [p for p in parts if p.get("id") != "reference" and (ids is None or p.get("id") in ids)]
    sol, who = [], []
    for p in sel:
        M = np.array(poses.get(p["id"]) or p["matrix"], float).reshape(4, 4).T
        try:
            ps = _solids_of(p, t, (bends or {}).get(p["id"]) or p.get("bend"))
        except Exception:
            continue
        for q, B in ps:
            q.place(M @ B)
            sol.append((len(who), q))
        who.append(p["id"])
    report = {pid: {"collide": [], "touch": []} for pid in who}
    hit: dict[tuple, list] = {}
    for i in range(len(sol)):
        for j in range(i + 1, len(sol)):
            (x, a), (y, b) = sol[i], sol[j]
            if x == y:
                continue                                   # 同一块弯板的两个硬段
            # 快速排除：两块板的包围盒离得远
            wa, wb = a.world, b.world
            if wa.shape[1] == 0 or wb.shape[1] == 0:
                continue
            lo_a, hi_a = wa[:3].min(1), wa[:3].max(1)
            lo_b, hi_b = wb[:3].min(1), wb[:3].max(1)
            if (lo_a > hi_b + 2 * t).any() or (lo_b > hi_a + 2 * t).any():
                continue
            c1, n1 = a.hits(b)
            c2, n2 = b.hits(a)
            q = hit.setdefault((x, y), [False, False])
            # 斜着切的榫头（墙板稍微倾斜的挂墙架）角上会叠一点点：和咬合的点数比，少于 5% 不算穿透
            if c1 + c2 > max(3, 0.05 * (n1 + n2)):
                q[0] = True
            elif n1 + n2 > 8:
                q[1] = True
    for (x, y), (bad, near) in hit.items():
        if bad or near:
            k = "collide" if bad else "touch"
            report[who[x]][k].append(who[y])
            report[who[y]][k].append(who[x])
    return report


# ------------------------------------------------------------------ D9：「放进设计」带上卡榫配对

def _inside_count(outer, pts) -> int:
    return sum(1 for q in pts if _inside(q, outer))


def _sketch_joint(p: dict, j: dict, t: float) -> dict | None:
    """把生成器记下的一条卡榫（名义坐标）换成二维画板的卡榫格式（web/sketch2d.js 的 jointMeta / mortiseMeta）：
    a → b 是「底线」（A 齿、B 齿都从它往外凸一个板厚；插槽是孔的中线），c = a + 朝外的单位法线（插槽：a + 左手法线），
    iv = A 齿的区间。boxes 的凸齿边 f 画在名义矩形的边上 = 底线；凹齿边 F 画在外面一个板厚，往里挪一个板厚才是底线。
    斜角的指接（angle ≠ 90）画板表示不了，不转。"""
    k, iv = j.get("k"), j.get("iv")
    if k not in ("f", "F", "h") or not iv or abs(abs(float(j.get("angle", 90))) - 90) > 1e-6:
        return None
    ax, ay = j["a"]
    bx, by = j["b"]
    L = math.hypot(bx - ax, by - ay)
    if L < 1e-6:
        return None
    ux, uy = (bx - ax) / L, (by - ay) / L
    lx, ly = -uy, ux                                          # 左手法线
    d = float(j.get("t") or t)
    fin = [float(x) for x in (iv[0][1] - iv[0][0], (iv[1][0] - iv[0][1]) if len(iv) > 1 else 0.0)]
    base = {"iv": [[round(s, 3), round(e, 3)] for s, e in iv], "k": len(iv), "depth": round(d, 4), "L": round(L, 3),
            "mode": "width", "count": len(iv), "tab": round(fin[0], 3), "gap": round(fin[1], 3), "gen": True}
    if k == "h":
        return {"type": "mortise", **base, "play": round(float(j.get("play") or 0), 4),
                "a": [ax, ay], "b": [bx, by], "c": [round(ax + lx, 4), round(ay + ly, 4)]}
    # 哪边是板里面：沿边取几处，往两侧各挪半个板厚，落在轮廓里的多的那边
    samples = [((ax + ux * L * s), (ay + uy * L * s)) for s in (0.1, 0.23, 0.37, 0.5, 0.63, 0.77, 0.9)]
    left = _inside_count(p["outer"], [(x + lx * d / 2, y + ly * d / 2) for x, y in samples])
    right = _inside_count(p["outer"], [(x - lx * d / 2, y - ly * d / 2) for x, y in samples])
    nx, ny = (-lx, -ly) if left >= right else (lx, ly)        # 朝外
    if k == "F":
        ax, ay, bx, by = ax - nx * d, ay - ny * d, bx - nx * d, by - ny * d
    r = lambda v: round(v, 4)  # noqa: E731
    return {"type": "a" if k == "f" else "b", **base, "a": [r(ax), r(ay)], "b": [r(bx), r(by)], "c": [r(ax + nx), r(ay + ny)]}


def _same_iv(u, v, L, tol=0.05) -> tuple[bool, bool]:
    """(正向一致, 反向一致)"""
    def eq(x, y):
        return len(x) == len(y) and all(abs(a[0] - b[0]) < tol and abs(a[1] - b[1]) < tol for a, b in zip(x, y))
    mir = [[L - e, L - s] for s, e in reversed(v)]
    return eq(u, v), eq(u, mir)


def sketch_joints(parts: list[dict], summary: dict, tol: float = 0.75) -> None:
    """给每块板加 part["sketch_joints"]：二维画板格式的卡榫。模型拼好了的，按 3D 位置找出配成对的两条边，写同一个 pair。

    配对的判断和画板的 mateOptions 一致：A 边的底线落在 B 边的底线上（两块板各取正面或反面），
    插槽是 A 边的底线落在孔中线往旁边挪半个板厚的地方。还要一样长、齿位一致（方向反了按镜像比）。"""
    import numpy as np
    t = float(summary.get("thickness") or 3.0)
    for p in parts:
        p["sketch_joints"] = [sj for sj in (_sketch_joint(p, j, t) for j in p.get("joints") or []) if sj]
    if not summary.get("assembled"):
        return

    def lines(p, j, shift=0.0):
        M = _np_matrix(p["matrix"])
        a, b = np.array(j["a"], float), np.array(j["b"], float)
        u = (b - a) / max(np.linalg.norm(b - a), 1e-9)
        v = np.array([-u[1], u[0]])
        out = []
        for s in ((shift, -shift) if shift else (0.0,)):
            for z in (0.0, float(j["depth"])):
                pa, pb = a + v * s, b + v * s
                out.append(((M @ [pa[0], pa[1], z, 1.0])[:3], (M @ [pb[0], pb[1], z, 1.0])[:3]))
        return out

    # 弯板的 matrix 只是整块板的位置，各段的真实位置要按弯法算：不参与配对（画板的磁吸也把它当平板）
    placed = [p for p in parts if p.get("id") != "reference" and _is_placed(p) and not p.get("bend")]
    A = [(p, j) for p in placed for j in p["sketch_joints"] if j["type"] == "a"]
    B = [(p, j) for p in placed for j in p["sketch_joints"] if j["type"] in ("b", "mortise")]
    LA = [lines(p, j) for p, j in A]
    LB = [lines(p, j, float(j["depth"]) / 2 if j["type"] == "mortise" else 0.0) for p, j in B]
    cands = []
    for ia, (pa, ja) in enumerate(A):
        la = LA[ia]
        for ib, (pb, jb) in enumerate(B):
            if pb is pa or abs(ja["L"] - jb["L"]) > 0.3:
                continue
            fwd, rev = _same_iv(ja["iv"], jb["iv"], jb["L"])
            if not (fwd or rev):
                continue
            lb = LB[ib]
            best = None
            for a0, a1 in la:
                for b0, b1 in lb:
                    if fwd:
                        e = max(np.linalg.norm(a0 - b0), np.linalg.norm(a1 - b1))
                        best = e if best is None else min(best, e)
                    if rev:
                        e = max(np.linalg.norm(a0 - b1), np.linalg.norm(a1 - b0))
                        best = e if best is None else min(best, e)
            if best is not None and best <= tol:
                cands.append((best, ia, ib))
    used_a, used_b, n = set(), set(), 0
    for _e, ia, ib in sorted(cands):
        if ia in used_a or ib in used_b:
            continue
        used_a.add(ia)
        used_b.add(ib)
        n += 1
        A[ia][1]["pair"] = B[ib][1]["pair"] = f"g{n}"
