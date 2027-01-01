"""快速建模自动装配普查：把模型库里的全部模型用默认参数跑一遍，统计每个模型能不能自动拼装。

用法：
    .venv/bin/python scripts/assembly_survey.py            # 打印汇总
    .venv/bin/python scripts/assembly_survey.py --write    # 同时重写 docs/assembly-survey.md

表里的数字全部由本脚本生成，不手填。分类是按「生成器画图时用到了哪些 boxes 的画法」推断的（见 classify），
用来给 D 线排优先级，不是严格的几何判定。
"""
from __future__ import annotations

import collections
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

import backend  # noqa: E402
import model3d  # noqa: E402
import boxes.edges as boxes_edges  # noqa: E402

DOC = os.path.join(ROOT, 'docs', 'assembly-survey.md')

# 卡榫类的边（两块板靠它连接）；FlexEdge 是活铰链（板要弯）
JOINT_EDGES = {
    'FingerJointEdge', 'FingerJointEdgeCounterPart', 'FingerHoleEdge', 'CrossingFingerHoleEdge',
    'StackableEdge', 'StackableEdgeTop', 'StackableFeet', 'StackableHoleEdgeTop', 'StackableHoleEdgeBottom',
    'DoveTailJoint', 'DoveTailJointCounterPart', 'ClickConnector', 'ClickEdge',
    'Slot', 'SlottedEdge', 'CabinetHingeEdge', 'ChestHinge', 'ChestHingeTop', 'ChestHingeFront',
    'Hinge', 'HingePin', 'SlideOnLidEdge', 'LidEdge', 'LidHoleEdge', 'LidRight', 'LidLeft',
    'LidSideRight', 'LidSideLeft', 'GroovedEdge', 'GroovedEdgeCounterPart', 'HandleEdge', 'HandleHoleEdge',
    'MountingEdge', 'RoundedTriangleEdge', 'RoundedTriangleFingerHolesEdge',
}
# 画非矩形板 / 非直角拼接常用的画法（出现就归到「非直角或异形」）
ANGLED_CALLS = ('polygonWall', 'polygonWalls', 'regularPolygonWall', 'trapezoidWall', 'trapezoidSideWall',
                'rectangularTriangle', 'flangedWall', 'roundedPlate')

CATEGORIES = ['直角指接', '直角 + 隔板 / 插孔', '非直角或异形', '弯板（活铰链）', '没有卡榫（平面件）', '默认参数生成不了']

_calls: collections.Counter = collections.Counter()
_patched = False


def _patch_edges() -> None:
    """给 boxes.edges 里每种边的 __call__ 套一层计数（只在普查脚本里生效，不改 boxes 源码文件）."""
    global _patched
    if _patched:
        return
    _patched = True
    for cname, cls in vars(boxes_edges).items():
        if not (isinstance(cls, type) and issubclass(cls, boxes_edges.BaseEdge)):
            continue
        orig = cls.__dict__.get('__call__')
        if orig is None:
            continue

        def wrapped(self, *a, __orig=orig, __name=cname, **kw):
            _calls['edge:' + __name] += 1
            return __orig(self, *a, **kw)
        cls.__call__ = wrapped

    orig_init = model3d.Recorder.__init__

    def rec_init(self, box):
        orig_init(self, box)
        for m in ANGLED_CALLS + ('fingerHolesAt', 'surroundingWall'):
            fn = getattr(box, m, None)
            if fn is None or m in box.__dict__:
                continue

            def w(*a, __fn=fn, __m=m, **kw):
                _calls['call:' + __m] += 1
                return __fn(*a, **kw)
            setattr(box, m, w)
    model3d.Recorder.__init__ = rec_init


def classify(parts: list[dict], calls: collections.Counter) -> str:
    joint = sum(n for k, n in calls.items() if k.startswith('edge:') and k[5:] in JOINT_EDGES)
    holes = calls['call:fingerHolesAt'] + calls['edge:FingerHoleEdge'] + calls['edge:CrossingFingerHoleEdge']
    if calls['edge:FlexEdge'] or calls['call:surroundingWall']:
        return '弯板（活铰链）'
    if not joint and not holes:
        return '没有卡榫（平面件）'
    real = [p for p in parts if p.get('label') != '校准尺']
    if any(calls['call:' + m] for m in ANGLED_CALLS) or any(p['kind'] != 'rect' for p in real):
        return '非直角或异形'
    return '直角 + 隔板 / 插孔' if holes else '直角指接'


def verify(parts: list[dict], t: float, groups: int = 1) -> dict:
    """已摆好的板：穿透对数、是否连通（按接触关系；一个模型拼成几组时，连通块不能比组数多）."""
    placed = [p for p in parts if model3d._is_placed(p)]
    ids = [p['id'] for p in placed]
    rep = model3d.pose_report(parts, t, {}, ids)
    collide = sum(len(v['collide']) for v in rep.values()) // 2
    seen: set[str] = set()
    comps = 0
    for start in ids:
        if start in seen:
            continue
        comps += 1
        stack = [start]
        seen.add(start)
        while stack:
            q = rep.get(stack.pop(), {'touch': [], 'collide': []})
            for nb in q['touch'] + q['collide']:
                if nb not in seen:
                    seen.add(nb)
                    stack.append(nb)
    return {'placed': len(placed), 'collide': collide, 'groups': comps, 'connected': bool(ids) and comps <= groups}


def survey_one(api: backend.Api, name: str) -> dict:
    _calls.clear()
    row = {'name': name, 'parts': 0, 'placed': 0, 'collide': 0, 'connected': False, 'how': '不能', 'error': ''}
    try:
        r = api.get_model(name, {})
    except Exception as exc:  # noqa: BLE001
        r = {'error': f'{type(exc).__name__}: {exc}'}
    calls = collections.Counter(_calls)
    if 'parts' not in r:
        row['category'] = '默认参数生成不了'
        row['error'] = str(r.get('error', '没有板件'))[:80]
        return row
    parts = [p for p in r['parts'] if p.get('label') != '校准尺' and p.get('id') != 'reference']
    row['parts'] = len(parts)
    row['category'] = classify(parts, calls)
    if r.get('assembled'):
        base = '试验算法' if r.get('auto') else '配方'
        if r.get('joint'):
            base = '自动' if r['joint'] == 'full' else base + ' + 自动'
            row.update(fit=r['joint_fit'], open=r['joint_open'], alts=len(r.get('alts') or []), known=bool(r.get('joint_known')))
        row['how'] = base
        row.update(verify(r['parts'], float(r['thickness']), int(r.get('joint_groups') or 1)))
    row['ok'] = bool(r.get('assembled')) and row['collide'] == 0 and row['connected']
    row['full'] = row['ok'] and row['placed'] == row['parts']
    return row


def survey() -> list[dict]:
    _patch_edges()
    api = backend.Api()
    rows = []
    for g in api.list_groups():
        for e in g['generators']:
            row = survey_one(api, e['name'])
            row['group'] = g['title']
            row['title'] = e.get('title') or e['name']
            rows.append(row)
    return rows


def summary(rows: list[dict]) -> dict:
    by_cat = {c: {'total': 0, 'assembled': 0, 'ok': 0, 'full': 0} for c in CATEGORIES}
    for r in rows:
        c = by_cat[r['category']]
        c['total'] += 1
        c['assembled'] += r['how'] != '不能'
        c['ok'] += bool(r.get('ok'))
        c['full'] += bool(r.get('full'))
    tot = {k: sum(c[k] for c in by_cat.values()) for k in ('total', 'assembled', 'ok', 'full')}
    return {'by_cat': by_cat, 'total': tot}


def render_md(rows: list[dict]) -> str:
    s = summary(rows)
    out = ['# 快速建模自动装配普查', '',
           '> 本文件由 `scripts/assembly_survey.py --write` 生成，不要手改。每个模型用默认参数生成一次。',
           '> 「能拼」= 软件给出了 3D 装配位置；「验收通过」= 摆好的板零穿透并且连通（一个模型拼成几组时，比如盒身 + 盒盖，每组各自连通）；「全部板都拼上」= 验收通过且没有剩下平放在旁边的板。',
           '> 「怎么拼」：配方 = 手写的摆法；自动 = `assembler.py` 只看轮廓自己认卡榫、自己摸索（D 线）；试验算法 = 按长宽高往 6 个面上试（通用算法拼不出来时才用）。',
           '> 「卡榫接上」= 装上的板自己的卡榫有多少接上了；「其它拼法」= 光看卡榫还有几种一样卡得上；「尺寸对照」= 换 5 种尺寸拼出来的配法一致，这次是按那套配法拼的。',
           '> **这张表只说明「能咬合」（不穿透、连得上、卡榫接得上），不说明「拼对」（和实物一样）**。拼对要对照成品照片看，结果在 `docs/assembly-photo-review.md`。',
           '> 分类按生成器用到的画法推断（活铰链 → 弯板；多边形 / 梯形等画法或非矩形板 → 非直角或异形；没有任何卡榫边 → 平面件），用来排优先级。', '',
           '## 汇总', '',
           '| 分类 | 模型数 | 能拼 | 验收通过 | 全部板都拼上 |', '|---|---:|---:|---:|---:|']
    for c in CATEGORIES:
        v = s['by_cat'][c]
        if v['total']:
            out.append(f"| {c} | {v['total']} | {v['assembled']} | {v['ok']} | {v['full']} |")
    t = s['total']
    out.append(f"| **合计** | **{t['total']}** | **{t['assembled']}** | **{t['ok']}** | **{t['full']}** |")
    out += ['', '## 每个模型', '',
            '| 模型 | 分组 | 分类 | 板件数 | 现在怎么拼 | 拼上的板 | 卡榫接上 | 其它拼法 | 尺寸对照 | 穿透对数 | 连通 | 结论 |',
            '|---|---|---|---:|---|---:|---:|---:|---|---:|---|---|']
    for r in sorted(rows, key=lambda q: (CATEGORIES.index(q['category']), q['name'])):
        if r['category'] == '默认参数生成不了':
            verdict = r['error']
        elif r['how'] == '不能':
            verdict = '平铺'
        elif r.get('full'):
            verdict = '✓ 全部拼上'
        elif r.get('ok'):
            verdict = f"部分（剩 {r['parts'] - r['placed']} 块平放）"
        else:
            verdict = '⚠ 拼了但验收不过'
        conn = '—' if r['how'] == '不能' else ('是' if r['connected'] else '否')
        fit, alts, known = (f"{r['fit']:.0%}", r['alts'] or '—', '是' if r['known'] else '—') if 'fit' in r else ('—', '—', '—')
        out.append(f"| {r['name']} | {r.get('group', '')} | {r['category']} | {r['parts']} | {r['how']} | "
                   f"{r['placed'] if r['how'] != '不能' else '—'} | {fit} | {alts} | {known} | {r['collide'] if r['how'] != '不能' else '—'} | {conn} | {verdict} |")
    return '\n'.join(out) + '\n'


def main() -> None:
    rows = survey()
    s = summary(rows)
    for c in CATEGORIES:
        v = s['by_cat'][c]
        if v['total']:
            print(f"{c}：{v['total']} 个，能拼 {v['assembled']}，验收通过 {v['ok']}，全部板都拼上 {v['full']}")
    t = s['total']
    print(f"合计：{t['total']} 个，能拼 {t['assembled']}，验收通过 {t['ok']}，全部板都拼上 {t['full']}")
    if '--write' in sys.argv:
        with open(DOC, 'w', encoding='utf-8') as f:
            f.write(render_md(rows))
        print('已写入', os.path.relpath(DOC, ROOT))


if __name__ == '__main__':
    main()
