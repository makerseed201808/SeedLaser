"""快速建模自动装配普查（D 线 D1）：能自动拼装的模型只增不减，拼出来的都要零穿透、全部连通；普查表是最新的。
这里验的是「能咬合」，不是「拼对」（和实物一样）。拼对要对照成品照片看，见 docs/assembly-photo-review.md。
运行：.venv/bin/python tests/py/test_assembly_survey.py

基线：
  2026-12-19 改算法之前：模型库 163 个，能拼 36 个（5 个配方 + 31 个试验算法），其中只有 7 个把全部板都拼上了。
  2026-12-19 加上按边配对（D2 ~ D4）之后，云端实测：能拼 85 个，全部验收通过，35 个把全部板都拼上。
  2026-12-19 对照 boxes.py 成品照片看过一遍之后，关掉 4 个摆得不对的（UnevenHeightBox、StackableBin、Rotary、PizzaShovel），
  并改了并列摆法的取舍和摆正朝向的规则：能拼 81 个，全部验收通过，36 个把全部板都拼上。
  2027-01-01 换成通用装配算法（assembler.py）、并把一次画好几块板的模型拆全（多认出 208 块板）之后：能拼 114 个，全部验收通过，
  63 个把全部板都拼上。
  2027-01-01 加上弯板装配（assembly_bend.py）之后：能拼 122 个，全部验收通过，74 个把全部板都拼上。
下面的下限比实测略低一点（换一台电脑 / 换 shapely 版本，个别模型可能差一两块板）；以后改装配算法，这三个数只能涨，不能跌
（看过实物 / 照片确认摆错的模型加进 model3d.JOINT_DENY 时除外，要在这里写明）。"""
import os
import sys

ROOT = os.path.join(os.path.dirname(__file__), '..', '..')
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
import assembly_survey as survey  # noqa: E402

BASE_ASSEMBLED, BASE_OK, BASE_FULL = 118, 118, 71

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

# 普查表和脚本现在的输出一致（改了算法要重新生成：scripts/assembly_survey.py --write）。
# 换一台电脑个别数字可能不同，所以默认只提示；SURVEY_STRICT=1 时不一致算失败（改算法的人在自己电脑上用）。
with open(survey.DOC, encoding='utf-8') as f:
    same = f.read() == survey.render_md(rows)
if not same:
    assert not os.environ.get('SURVEY_STRICT'), 'docs/assembly-survey.md 不是最新的，请运行 scripts/assembly_survey.py --write'
    print('提示：docs/assembly-survey.md 和这台电脑上算出来的不完全一样（可运行 scripts/assembly_survey.py --write 更新）')

print(f"PASS test_assembly_survey：{tot['total']} 个模型，能拼 {tot['assembled']}，验收通过 {tot['ok']}，全部板都拼上 {tot['full']}"
      + ('；普查表是最新的' if same else ''))
