"""D 线 D9b：快速建模的模型「放进设计」后带上卡榫配对（真实界面）。
ClosedBox：画板的「连接」清单里 12 对指接卡榫、二维检查没有问题；回到 3D 检查后 12 对全部 ✓（按画板的配合规则 mateOptions 算，和模型摆放一致）；
ABox：8 对，其中 4 对插槽（T 型）；同一个模型放两次配对号不串；保存再打开卡榫还在；
「按卡榫自动拼装」的结果和去掉这些卡榫时完全一样（ClosedBox、ABox、TypeTray、Arcade）。带断言。"""
import asyncio, json, os, sys
from playwright.async_api import async_playwright
OUT = os.environ.get('E2E_OUT', '/tmp/seedboxes-e2e/')
D = 'window.__seedDebug'
CONNS = f"""(()=>{{const c={D}.sketchEd.connections(); return {{pairs:c.pairs.map(p=>({{ok:p.ok, n:p.ends.length, tee:p.tee, why:p.reasons, pids:p.ends.map(e=>e.pid)}})), singles:c.singles.length, mortises:c.mortises.length}};}})()"""
POSES = f"""JSON.stringify(Object.entries({D}.W.project.poses||{{}}).sort().map(([k,m])=>[k, m.map(v=>Math.round(v*100)/100)]))"""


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

        async def to_design(name, new=True):
            """快速建模选模型 → 「放进设计」，停在二维画板。new=False：放进当前设计（从设计里去快速建模再放）"""
            await pg.evaluate(f"window.SeedApp.select('{name}')")
            await pg.wait_for_function(f"{D}.W.name === '{name}'", timeout=30000)
            await pg.wait_for_timeout(1500)
            if await pg.evaluate("document.querySelector('#tab-3d').offsetParent !== null"):
                await pg.click('#tab-3d')
            await pg.wait_for_function(f"{D}.W.model && {D}.W.name === '{name}' && !{D}.W.stale && {D}.view && {D}.view.objects.size > 0", timeout=60000)
            await pg.wait_for_timeout(800)
            # 已经有设计时主按钮是「放进「某设计」」，旁边「放进新设计」
            fresh = new and await pg.evaluate("!document.querySelector('#btn-to-new').classList.contains('hidden')")
            await pg.click('#btn-to-new' if fresh else '#btn-to-design')
            await pg.wait_for_selector('#sk-host:not(.hidden)', timeout=30000)
            await pg.wait_for_timeout(2500)

        async def back_3d():
            await pg.click('.sk-back')
            await pg.wait_for_function(f"{D}.W.model && {D}.W.model.free && !{D}.W.stale", timeout=30000)
            await pg.wait_for_function(f"{D}.W.pose && {D}.W.pose.report", timeout=30000)
            await pg.wait_for_timeout(1500)

        async def states():
            return await pg.evaluate(f"Object.values({D}.W.connStates||{{}}).map(s=>s.state)")

        # ---- ClosedBox：12 对
        await to_design('ClosedBox')
        c = await pg.evaluate(CONNS)
        pairs = c['pairs']
        check(len(pairs) == 12 and all(q['n'] == 2 and len(set(q['pids'])) == 2 for q in pairs), f"ClosedBox：连接清单 {len(pairs)} 对，每对在两块不同的板上")
        check(all(q['ok'] for q in pairs) and c['singles'] == 0, f"ClosedBox：二维检查全部没问题（{[q['why'] for q in pairs if not q['ok']][:2]}）")
        card = await pg.evaluate("(()=>{const c=document.querySelector('.sk-conns'); return c && !c.classList.contains('hidden') ? c.querySelector('.sk-conn-n').textContent : null;})()")
        check(card is not None and card.startswith('12 对'), f'「连接」卡片显示出来：{card}')
        await pg.screenshot(path=OUT + 'asm3_closedbox_2d.png')
        await back_3d()
        st = await states()
        check(len(st) == 12 and all(s == 'ok' for s in st), f'ClosedBox：3D 检查 12 对全部 ✓（{st}）')

        # ---- 保存 → 打开：卡榫还在
        n0 = await pg.evaluate("Object.values(window.SeedWorkshop.getProject().sketches).reduce((s,k)=>s+k.items.reduce((u,it)=>u+(it.joints||[]).length,0),0)")
        check(n0 == 24, f'保存的项目里有 24 条卡榫边（{n0}）')
        saved = await pg.evaluate("JSON.stringify(window.SeedWorkshop.getProject())")
        await pg.evaluate("window.SeedWorkshop.setProject(JSON.parse(%s))" % json.dumps(saved))
        await pg.wait_for_function(f"{D}.W.model && !{D}.W.stale", timeout=30000)
        await pg.wait_for_timeout(1500)
        n1 = await pg.evaluate("Object.values(window.SeedWorkshop.getProject().sketches).reduce((s,k)=>s+k.items.reduce((u,it)=>u+(it.joints||[]).length,0),0)")
        check(n1 == 24, f'打开以后卡榫还在（{n1}）')

        # ---- 自动拼装：和去掉生成器卡榫时一模一样
        async def auto_same(name):
            await pg.click('#parts-panel [data-k=flat]')
            await pg.wait_for_timeout(600)
            m1 = await pg.evaluate(f'{D}.freeAutoAssemble()')
            await pg.wait_for_timeout(800)
            p1 = await pg.evaluate(POSES)
            n = len(json.loads(p1))
            await pg.evaluate(f"(()=>{{const W={D}.W; Object.values(W.project.sketches).forEach(k=>k.items.forEach(it=>{{ delete it.joints; }}));}})()")
            await pg.click('#parts-panel [data-k=flat]')
            await pg.wait_for_timeout(600)
            await pg.evaluate(f'{D}.freeAutoAssemble()')
            await pg.wait_for_timeout(800)
            p2 = await pg.evaluate(POSES)
            check(n > 0 and p1 == p2, f'{name}：按卡榫自动拼装拼上 {n} 块，和不带卡榫时的结果一样（{(m1 or "")[:40]}）')
            return n

        k = await auto_same('ClosedBox')
        check(k == 6, f'ClosedBox 6 块都拼上（{k}）')

        # ---- ABox：8 对，4 对插槽；再放一个进同一个设计，配对号不串
        await to_design('ABox')
        c = await pg.evaluate(CONNS)
        check(len(c['pairs']) == 8 and sum(1 for q in c['pairs'] if q['tee']) == 4 and all(q['ok'] for q in c['pairs']), f"ABox：{len(c['pairs'])} 对，插槽 {sum(1 for q in c['pairs'] if q['tee'])} 对，二维检查没问题")
        await back_3d()
        st = await states()
        check(len(st) == 8 and all(s == 'ok' for s in st), f'ABox：3D 检查 8 对全部 ✓（{st}）')
        # 从设计里去快速建模再放一个 ABox（放进当前设计）
        await to_design('ABox', new=False)
        c = await pg.evaluate(CONNS)
        check(len(c['pairs']) == 16 and all(q['n'] == 2 for q in c['pairs']), f"放两个 ABox：{len(c['pairs'])} 对，每对还是两条边（配对号没串）")
        await back_3d()
        n = await pg.evaluate(f"{D}.W.project.free.parts.length")
        check(n == 10, f'两个 ABox 一共 10 块板（{n}）：第二个没有压在第一个上面')          # 2027-01-02：原来这里没查，叠板时是 66 块也算通过
        k = await auto_same('两个 ABox')
        check(k == 10, f'两个 ABox 自动拼装 10 块都拼上（{k}）')

        for name in ('TypeTray', 'Arcade'):
            await to_design(name)
            c = await pg.evaluate(CONNS)
            check(len(c['pairs']) >= (28 if name == 'TypeTray' else 20), f"{name}：连接清单 {len(c['pairs'])} 对")
            await back_3d()
            st = await states()
            check(st and all(s == 'ok' for s in st), f'{name}：3D 检查 {len(st)} 对全部 ✓（不是 ✓ 的：{[s for s in st if s != "ok"]}）')
            await auto_same(name)
        await pg.screenshot(path=OUT + 'asm3_arcade.png')
        check(not errs, f'界面没有报错（{errs[:2]}）')
        await b.close()
    print('PASS asm3：放进设计带上卡榫配对——连接清单、3D 检查全部 ✓、保存 / 打开、配对号不串，自动拼装结果不变' if ok else 'FAIL asm3')
    sys.exit(0 if ok else 1)

asyncio.run(main())
