"""快速建模自动装配普查（D 线 D1）：能自动拼装的模型只增不减，拼出来的都要零穿透、全部连通；普查表是最新的。
运行：.venv/bin/python tests/py/test_assembly_survey.py

基线（2026-12-19，改算法之前）：模型库 163 个，能拼 36 个（5 个配方 + 31 个试验算法），36 个都验收通过，
其中只有 7 个把全部板都拼上了（其余 29 个还有板平放在旁边）。以后改装配算法，这三个数只能涨，不能跌。"""
import os
import sys

ROOT = os.path.join(os.path.dirname(__file__), '..', '..')
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
import assembly_survey as survey  # noqa: E402

BASE_ASSEMBLED, BASE_OK, BASE_FULL = 36, 36, 7

rows = survey.survey()
s = survey.summary(rows)
tot = s['total']
assert tot['total'] == len({r['name'] for r in rows}) >= 160, tot
assert all(r['category'] in survey.CATEGORIES for r in rows)

# 拼了的都要验收通过：零穿透、全部连通
bad = [(r['name'], r['collide'], r['connected']) for r in rows if r['how'] != '不能' and not r['ok']]
assert not bad, ('拼了但有穿透或没连通', bad)

assert tot['assembled'] >= BASE_ASSEMBLED, ('能拼的模型变少了', tot)
assert tot['ok'] >= BASE_OK, ('验收通过的模型变少了', tot)
assert tot['full'] >= BASE_FULL, ('全部板都拼上的模型变少了', tot)

# 5 个手写配方的模型必须全部板都拼上
for name in ('ABox', 'ClosedBox', 'UniversalBox', 'BasedBox', 'TypeTray'):
    r = next(q for q in rows if q['name'] == name)
    assert r['how'] == '配方' and r['full'], r

# 默认参数生成不了的只有两个要先填布局的
failed = sorted(r['name'] for r in rows if r['category'] == '默认参数生成不了')
assert failed == ['GridfinityTrayLayout', 'TrayLayout'], failed

# 普查表和脚本现在的输出一致（改了算法要重新生成：scripts/assembly_survey.py --write）
with open(survey.DOC, encoding='utf-8') as f:
    assert f.read() == survey.render_md(rows), 'docs/assembly-survey.md 不是最新的，请运行 scripts/assembly_survey.py --write'

print(f"PASS test_assembly_survey：{tot['total']} 个模型，能拼 {tot['assembled']}，验收通过 {tot['ok']}，全部板都拼上 {tot['full']}；普查表是最新的")
