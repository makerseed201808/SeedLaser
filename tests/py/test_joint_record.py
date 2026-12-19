"""D 线 D2：生成模型时记下每块板的指接卡榫（凸齿边 / 凹齿边 / 插孔 / 活铰链），而且不改变画出来的图。
运行：.venv/bin/python tests/py/test_joint_record.py"""
import json
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(__file__), '..', '..')
sys.path.insert(0, ROOT)
import backend  # noqa: E402
import model3d  # noqa: E402

api = backend.Api()
NAMES = ['ClosedBox', 'ABox', 'TypeTray', 'RoundedBox', 'DividerTray', 'RegularBox', 'CardBox', 'FlexBox']


def svg(name):
    r = api.preview(name, {})
    assert 'svg' in r, (name, r)
    # 文件头里有生成时间（精确到秒），比较前去掉
    return re.sub(r'(Creation date: |<dc:date>)[0-9: -]+', r'\1', r['svg'])


# 1) 记录用的钩子装上前后，导出的图逐字节相同
assert not model3d._EDGE_HOOKS_INSTALLED, '钩子应该在第一次生成 3D 模型时才装'
before = {n: svg(n) for n in NAMES}
assert before == {n: svg(n) for n in NAMES}, '同一个模型生成两次应该一样（否则下面的比较没有意义）'
models = {n: api.get_model(n, {}) for n in NAMES}
assert model3d._EDGE_HOOKS_INSTALLED
after = {n: svg(n) for n in NAMES}
for n in NAMES:
    assert before[n] == after[n], f'{n}：装上记录钩子之后导出的图变了'

# 2) 记下来的内容能直接发给界面（JSON），没有混进内部对象
for n, r in models.items():
    assert 'parts' in r, (n, r)
    json.dumps(r)


def parts(name):
    return [p for p in models[name]['parts'] if p.get('id') != 'reference']


def kinds(p):
    return ''.join(sorted(j['k'] for j in p['joints']))


# 3) ClosedBox：6 块板、24 条指接边（12 凸 + 12 凹，正好配成 12 对）；凸齿线在名义矩形的边上，凹齿线在外面一个板厚
t = models['ClosedBox']['thickness']
cb = parts('ClosedBox')
assert len(cb) == 6
js = [j for p in cb for j in p['joints']]
assert sorted(j['k'] for j in js).count('f') == 12 and sorted(j['k'] for j in js).count('F') == 12, kinds
for p in cb:
    for j in p['joints']:
        assert abs(j['len'] - 94.0) < 1e-6 and j['angle'] == 90.0, j
        on = [v for v in (j['a'][0], j['a'][1], j['b'][0], j['b'][1])]
        if j['k'] == 'f':
            assert all(min(abs(v), abs(v - 94.0)) < 1e-6 for v in on), ('凸齿线应在名义矩形的边上', j)
        else:
            assert any(abs(v + t) < 1e-6 or abs(v - 94.0 - t) < 1e-6 for v in on), ('凹齿线应在外面一个板厚', j)

# 4) ABox：四面墙各有一排插孔（底板的齿插进去），孔的中线在墙底边外侧半个板厚
ab = parts('ABox')
walls = [p for p in ab if 'h' in kinds(p)]
assert len(walls) == 4, [kinds(p) for p in ab]
for p in walls:
    rows = [j for j in p['joints'] if j['k'] == 'h']
    assert len(rows) == 1 and abs(rows[0]['len'] - p['w']) < 1e-6, rows
    assert abs(rows[0]['a'][1] + t / 2) < 1e-6 and abs(rows[0]['b'][1] + t / 2) < 1e-6, rows
bottom = [p for p in ab if kinds(p) == 'ffff']
assert len(bottom) == 1

# 5) TypeTray：底板上有隔板用的插孔排
tt = parts('TypeTray')
assert any(kinds(p).count('h') >= 4 for p in tt), [kinds(p) for p in tt]

# 6) 活铰链的板带 X 标记（圆角盒子的侧壁），别的板没有
for n in ('RoundedBox', 'FlexBox'):
    flex = [p for p in parts(n) if 'X' in kinds(p)]
    assert len(flex) >= 1, (n, [kinds(p) for p in parts(n)])
assert not any('X' in kinds(p) for n in ('ClosedBox', 'ABox', 'TypeTray', 'CardBox') for p in parts(n))

print(f'PASS test_joint_record：{len(NAMES)} 个模型装上记录钩子前后导出的图逐字节相同；ClosedBox 12 凸 + 12 凹、ABox 四面墙各一排插孔、活铰链板带标记')
