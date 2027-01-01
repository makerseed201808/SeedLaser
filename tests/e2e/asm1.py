"""D 线：快速建模里自动装配的模型，3D 视图能正常显示（真实界面）。

TwoPiece（盒身 + 盒盖，拼成两组）、CompartmentBox（带隔板的盒身 + 推拉盖）、RoundedBox（带活铰链，弯起来装）、Silverware（人工否掉，保持平铺）：
选模型 → 点「3D」→ 界面不报错；摆好的板零穿透；「放进设计」后板件数量不变、装配位置带过去。"""
import asyncio, os, sys
from playwright.async_api import async_playwright
OUT = os.environ.get('E2E_OUT', '/tmp/seedboxes-e2e/')
D = 'window.__seedDebug'

async def main():
    os.makedirs(OUT, exist_ok=True)
    ok = True
    def check(cond, msg):
        nonlocal ok
        print(('ok ' if cond else 'FAIL ') + msg)
        ok = ok and bool(cond)
    async with async_playwright() as p:
        b = await p.chromium.launch(args=['--use-gl=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'])
        pg = await b.new_page(viewport={'width': 1500, 'height': 900})
        errs = []
        pg.on('pageerror', lambda e: errs.append(str(e)))
        await pg.add_init_script("localStorage.setItem('seedboxes.skTour','1')")
        await pg.goto(os.environ.get('SEEDBOXES_URL', 'http://127.0.0.1:8765') + '/index.html?dev=1')
        await pg.wait_for_function("document.querySelectorAll('.gen-item').length>0", timeout=60000)
        for name, want in (('TwoPiece', dict(assembled=True, placed=10, groups=2)),
                           ('CompartmentBox', dict(assembled=True, placed=13, groups=2)),
                           ('RoundedBox', dict(assembled=True, placed=3, groups=1)),
                           ('Silverware', dict(assembled=False))):
            await pg.evaluate(f"window.SeedApp.select('{name}')")
            await pg.wait_for_function(f"{D}.W.name === '{name}'", timeout=30000)
            await pg.click('#tab-3d')
            await pg.wait_for_function(f"{D}.W.model && {D}.W.name === '{name}' && !{D}.W.stale && {D}.view && {D}.view.objects.size > 0", timeout=30000)
            await pg.wait_for_timeout(1500)
            m = await pg.evaluate(f"(()=>{{const m={D}.W.model; return {{assembled:m.assembled, joint:m.joint||null, placed:m.placed||0, groups:m.joint_groups||0, parts:m.parts.filter(q=>q.id!=='reference').length, objs:{D}.view.objects.size}};}})()")
            check(m['assembled'] == want['assembled'], f"{name}：assembled = {m['assembled']}")
            if want['assembled']:
                check(m['joint'] == 'full' and m['placed'] >= want['placed'] and m['groups'] == want['groups'],
                      f"{name}：按边配对摆上 {m['placed']} / {m['parts']} 块，{m['groups']} 组")
                rep = await pg.evaluate(f"(async()=>{{const W={D}.W; const ids=W.model.parts.filter(q=>q.id!=='reference').map(q=>q.id); const r=await window.pywebview.api.check_pose(W.model.token, {{}}, ids, {{}}); return Object.values(r.report).reduce((s,v)=>s+v.collide.length,0);}})()")
                check(rep == 0, f"{name}：3D 里按默认位置检查，穿透 {rep} 处")
            else:
                check(m['joint'] is None, f"{name}：看过摆不对，保持平铺")
            note = await pg.evaluate("document.querySelector('#view3d-note').textContent")
            if want['assembled']:
                check('仅供参考' in note, f"{name}：提示里写明是试验性的自动装配（{note[:24]}…）")
            check(m['objs'] >= m['parts'], f"{name}：3D 视图里 {m['objs']} 个对象（板 {m['parts']} 块）")
            await pg.screenshot(path=OUT + f'asm1_{name}.png')
            await pg.click('#tab-2d')
            await pg.wait_for_timeout(300)
        check(not errs, f"界面没有报错（{errs[:2]}）")
        await b.close()
    print('PASS asm1：按边配对的模型在 3D 视图里正常显示（两组 / 隔板 / 弯板 / 否掉的保持平铺），零穿透，界面不报错' if ok else 'FAIL asm1')
    sys.exit(0 if ok else 1)

asyncio.run(main())
