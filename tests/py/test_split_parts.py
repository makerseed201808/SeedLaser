"""一次画好几块板的模型（boxes 的 rectangularTriangle(num=2) 之类）：每块板都要进板件清单和 3D，不能只认一块。
运行：.venv/bin/python tests/py/test_split_parts.py

2026-12-31 之前只认最大的那块，其余的板不在清单里、3D 里看不到（28 个模型少了 208 块板，例如 MagazineFile 少一块侧板、
WallSlottedHolder 少 6 块三角撑板）；改其中一块的二维草图时，另外几块会从导出的图纸里消失。
"""
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(__file__), '..', '..')
sys.path.insert(0, ROOT)
import backend  # noqa: E402

api = backend.Api()


def parts(name):
    r = api.get_model(name, {})
    assert 'parts' in r, (name, r)
    return [p for p in r['parts'] if p['id'] != 'reference']


def size(p):
    return (round(p['bbox'][2] - p['bbox'][0]), round(p['bbox'][3] - p['bbox'][1]))


# 1) 板数够、同样大小的板都在
for name, want, same in (('MagazineFile', 5, (206, 303, 2)), ('WallSlottedHolder', 9, (103, 123, 7)), ('WallChiselHolder', 9, (45, 123, 7)),
                         ('PhoneHolder', 6, (76, 156, 2)), ('NemaMount', 5, (29, 29, 2)), ('Tetris', 8, None), ('Console', 7, None)):
    ps = parts(name)
    assert len(ps) == want, (name, '应该有', want, '块板，现在', len(ps))
    ids = [p['id'] for p in ps]
    assert len(ids) == len(set(ids)), (name, 'id 重复', ids)
    if same:
        assert sum(size(p) == same[:2] for p in ps) == same[2], (name, [size(p) for p in ps])

# 1b) 侧板画到一半又画了别的板：侧板的插孔还在侧板上，不会变成一块 6 × 3 的「板」
for name, n in (('StackableBin', 9), ('WallStackableBin', 11)):
    ps = parts(name)
    side = [p for p in ps if p['label'] in ('left', 'right', 'left side', 'right side')]
    assert len(side) == 2 and all(len(p['holes']) == n for p in side), (name, [(p['label'], len(p['holes'])) for p in ps])
    assert all(min(size(p)) > 6 for p in ps), (name, [size(p) for p in ps])
# 1c) 轮廓首尾差 0.11 mm 的侧板也是板
assert sum(size(p)[0] > 60 and (p['label'] or '').endswith('Side') or 'Side' in (p['label'] or '') and min(size(p)) > 20 for p in parts('DinRailBox')) == 2

# 2) 原来就有的板 id 不变（已保存的项目按 id 存开孔 / 文字），拆出来的叫「原 id-2、-3……」
ids = [p['id'] for p in parts('WallSlottedHolder')]
assert ids == ['part-1', 'part-2', 'part-3'] + [f'part-3-{k}' for k in range(2, 8)], ids
assert [p['id'] for p in parts('MagazineFile')] == ['part-1', 'part-2', 'part-3', 'part-1005', 'part-1005-2']

# 3) 不是板的不拆：孔洞图案；切到板边上的大孔（Rotary）
for name in ('HolePattern', 'NemaPattern', 'SevenSegmentPattern', 'FanHole'):
    assert not any(p.get('split') for p in parts(name)), name
assert not any(p.get('split') for p in parts('Rotary'))


# 4) 导出：什么都不改时图纸一条线不差；「不使用」拆出来的板时只少那一块；在它上面开孔，孔开在那块板上
def loops(svg):
    """图纸里的线：每条记外框 (x0, y0, x1, y1)。"""
    out = []
    for d in re.findall(r'<path d="([^"]+)"', svg):
        x = y = 0.0
        for cmd, arg in re.findall(r'([MLHVCZ])([^MLHVCZ]*)', d):
            v = [float(q) for q in arg.split()]
            if cmd == 'M':
                out.append([v[0], v[1], v[0], v[1]])
            if cmd == 'H':
                x = v[-1]
            elif cmd == 'V':
                y = v[-1]
            elif v:
                x, y = v[-2:]
            o = out[-1]
            out[-1] = [min(o[0], x), min(o[1], y), max(o[2], x), max(o[3], y)]
    return sorted(tuple(round(q, 1) for q in o) for o in out)


def sizes(ls):
    return sorted((round(q[2] - q[0]), round(q[3] - q[1])) for q in ls)


plain = loops(api.preview('MagazineFile', {})['svg'])
assert sizes(plain).count((206, 303)) == 2, sizes(plain)
off = loops(api.preview('MagazineFile', {}, {'disabled': ['part-1005-2']})['svg'])
assert sizes(off).count((206, 303)) == 1 and len(off) == len(plain) - 1, (sizes(off), sizes(plain))
p2 = next(p for p in parts('MagazineFile') if p['id'] == 'part-1005-2')
hole = {'id': 'a', 'type': 'circle', 'x': p2['bbox'][0] + 60, 'y': p2['bbox'][1] + 30, 'd': 20, 'mode': 'cut'}
with_hole = loops(api.preview('MagazineFile', {}, {'edits': {'part-1005-2': [hole]}})['svg'])
new = [q for q in with_hole if q not in plain]
assert len(with_hole) == len(plain) + 1 and len(new) == 1 and sizes(new) == [(20, 20)], (len(with_hole), len(plain), new)
second = [q for q in plain if sizes([q]) == [(206, 303)]]
inside = [q for q in second if q[0] < new[0][0] and new[0][2] < q[2] and q[1] < new[0][1] and new[0][3] < q[3]]
assert inside, ('孔应该在侧板里面', new, second)

# 5) 改了其中一块的二维草图，别的板照常在图纸里（以前整组都换成草图的内容，另一块侧板就从图纸里没了）
sq = {'closed': True, 'segs': [[x, y, 0, 0, 0, 0] for x, y in ((0, 0), (50, 0), (50, 50), (0, 50))]}
r = sizes(loops(api.preview('MagazineFile', {}, {'sketches': {'part-1005': {'items': [{'id': 'a', 'mode': 'cut', 'paths': [sq]}]}}})['svg']))
assert r.count((50, 50)) == 1 and r.count((206, 303)) == 1, ('另一块侧板应该还在', r)

print('PASS test_split_parts：一次画几块板的模型板数齐全；原有 id 不变；孔洞图案不拆；导出只动该动的那块；改一块不丢另一块')
