"""弯板（活铰链）在真实界面里：圆角盒、鞋盒这类带活铰链的板沿圆角弯起来装。

快速建模：圆角盒 3 块全拼上，侧壁在 3D 里是弯的（占地从 350 mm 长变成一个方框）、零穿透；装配顺序说「弯起来…套上去」；
放进设计：弯好的样子带过去，保存 / 打开后还在；「拆开平铺」摊平；「按卡榫自动拼装」又弯起来，撤销手动移动不受影响；
「一键造物 → 圆角盒子」的 3 块板也能自动拼；照着实物图拼（拿软件自己的截图当照片）时弯板不出错。带断言。"""
import asyncio
import base64
import os
import sys

from _kit import *

COLLIDE = f"""(async()=>{{const W={D}.W; const ids=W.model.parts.filter(q=>q.id!=='reference').map(q=>q.id); const free=W.name==='FreeDesign';
  const bends=Object.fromEntries(W.model.parts.map(q=>[q.id, free ? (W.project.bends||{{}})[q.id] : q.bend]).filter(([,b])=>b));
  const r=await window.pywebview.api.check_pose(W.model.token, W.project.poses||{{}}, ids, W.project.sketches||{{}}, bends); return r.error || Object.values(r.report).reduce((s,v)=>s+v.collide.length,0);}})()"""
# 每块板在 3D 里占多大（长宽高从大到小）
SIZES = f"""(()=>{{const v={D}.view, T={D}.THREE; v.root.updateMatrixWorld(true); return Object.fromEntries([...v.objects].map(([id,o])=>{{const s=new T.Box3().setFromObject(o.mesh).getSize(new T.Vector3()); return [id,[s.x,s.y,s.z].sort((a,b)=>b-a).map(x=>Math.round(x*10)/10)];}}));}})()"""


async def main():
    os.makedirs(OUT, exist_ok=True)
    good = True

    def check(cond, msg):
        nonlocal good
        print(('ok ' if cond else 'FAIL ') + msg)
        good = good and bool(cond)
    async with async_playwright() as p:
        b = await p.chromium.launch(args=['--use-gl=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'])
        pg = await b.new_page(viewport={'width': 1500, 'height': 900})
        k = Kit(pg)
        await pg.add_init_script("localStorage.setItem('seedboxes.skTour','1')")
        await pg.goto(URL)
        await pg.wait_for_function("document.querySelectorAll('.gen-item').length>0", timeout=60000)
        note = lambda: pg.evaluate("document.querySelector('#view3d-note').textContent")          # noqa: E731
        sizes = lambda: pg.evaluate(SIZES)                                                         # noqa: E731

        async def quick(name):
            await pg.evaluate(f"window.SeedApp.select('{name}')")
            await pg.wait_for_function(f"{D}.W.name === '{name}'", timeout=30000)
            await pg.click('#tab-3d')
            await pg.wait_for_function(f"{D}.W.model && {D}.W.name === '{name}' && !{D}.W.stale && {D}.view && {D}.view.objects.size > 0", timeout=40000)
            await pg.wait_for_timeout(1000)

        # ---- 快速建模
        for name, n, bent, most in (('Shoe', 6, 1, 140), ('HeartBox', 4, 2, 160), ('FlexBox3', 8, 1, 110), ('RoundedBox', 3, 1, 101)):
            await quick(name)
            m = await pg.evaluate(f"(()=>{{const m={D}.W.model; return {{placed:m.placed, bent:m.parts.filter(q=>q.bend).map(q=>q.id)}};}})()")
            s = await sizes()
            big = max(s[i][0] for i in m['bent']) if m['bent'] else 0
            check(m['placed'] == n and len(m['bent']) == bent and big < most, f"{name}：拼上 {m['placed']} / {n} 块，{len(m['bent'])} 块弯板弯起来了（占地 {big} mm）")
            check(await pg.evaluate(COLLIDE) == 0, f'{name}：零穿透')
            await pg.screenshot(path=os.path.join(OUT, f'bend1_{name}.png'))
            if name != 'RoundedBox':
                await pg.click('#tab-2d')
                await pg.wait_for_timeout(200)
        await pg.click('#parts-panel [data-asm=steps]')
        await pg.wait_for_selector('#parts-panel .asm-steps li', timeout=20000)
        steps = await pg.evaluate("[...document.querySelectorAll('#parts-panel .asm-steps li')].map(q=>q.textContent)")
        check(len(steps) == 3 and any('弯起来' in x and '套上去' in x for x in steps), f'装配顺序：{steps}')
        await pg.click('#parts-panel [data-asm=steps]')
        await pg.wait_for_timeout(300)
        wall = await pg.evaluate(f"{D}.W.model.parts.find(q=>q.bend).id")
        check((await sizes())[wall][0] < 101, '停止演示后侧壁还是弯的')

        # ---- 放进设计
        await pg.click('#btn-to-design')
        await pg.wait_for_selector('#sk-host:not(.hidden)', timeout=30000)
        await pg.wait_for_timeout(2500)
        await pg.click('.sk-back')
        await pg.wait_for_timeout(2500)
        st = await pg.evaluate(f"(()=>{{const W={D}.W; return {{n:W.model.parts.length, poses:Object.keys(W.project.poses||{{}}).length, bends:Object.keys(W.project.bends||{{}})}};}})()")
        check(st['n'] == 3 and st['poses'] == 3 and len(st['bends']) == 1, f'放进设计：3 块板，装配位置和弯法都带过来了（{st}）')
        wall = st['bends'][0]
        s = (await sizes())[wall]
        check(s[0] < 101 and await pg.evaluate(COLLIDE) == 0, f'设计里的侧壁也是弯的（占地 {s}），零穿透')
        await pg.screenshot(path=os.path.join(OUT, 'bend1_design.png'))

        # 保存 → 打开
        r = await pg.evaluate("(()=>{const q=window.SeedWorkshop.getProject(); window.__saved=JSON.stringify(q); return Object.keys(q.bends||{}).length;})()")
        check(r == 1, '保存的项目里有弯法')
        await pg.click('#parts-panel [data-k=flat]')
        await pg.wait_for_timeout(900)
        s = (await sizes())[wall]
        check(s[0] > 340, f'拆开平铺：侧壁摊平（{s}）')
        check(await pg.evaluate("window.SeedWorkshop.getProject().bends") is None, '平铺以后保存的项目里没有弯法')
        await pg.evaluate("window.SeedWorkshop.setProject(JSON.parse(window.__saved))")
        await pg.wait_for_function(f"{D}.W.model && !{D}.W.stale && {D}.view.objects.get('{wall}') && {D}.view.objects.get('{wall}').bend", timeout=30000)
        await pg.wait_for_timeout(600)
        check((await sizes())[wall][0] < 101, '打开以后侧壁还是弯的')

        # 平铺 → 自动拼装
        await pg.click('#parts-panel [data-k=flat]')
        await pg.wait_for_timeout(500)
        msg = await pg.evaluate(f'{D}.freeAutoAssemble()')
        await pg.wait_for_timeout(1200)
        n = await pg.evaluate(f"Object.keys({D}.W.project.poses).length")
        s = (await sizes())[wall]
        check(n == 3 and s[0] < 101 and '沿圆角弯起来' in msg and await pg.evaluate(COLLIDE) == 0, f'按卡榫自动拼装：{msg}（侧壁占地 {s}）')
        await pg.screenshot(path=os.path.join(OUT, 'bend1_auto.png'))

        # 照着实物图拼：弯板按弯好的样子去比
        png = await pg.evaluate(f"(async()=>{{const v={D}.view; v.lookFrom(-55, 30); await new Promise(r=>setTimeout(r,900)); v.grid.visible=false; v.renderer.render(v.scene,v.camera); const q=v.renderer.domElement.toDataURL('image/png'); v.grid.visible=true; return q;}})()")
        shot = os.path.join(OUT, 'bend1_photo.png')
        with open(shot, 'wb') as f:
            f.write(base64.b64decode(png.split(',')[1]))
        async with pg.expect_file_chooser() as fc:
            await pg.click('#parts-panel [data-k=photo]')
        await (await fc.value).set_files(shot)
        await pg.wait_for_function(f'{D}.W.asm && {D}.W.asm.photo', timeout=120000)
        await pg.wait_for_timeout(900)
        fit = await pg.evaluate(f'{D}.W.asm.photo.fit')
        check(fit > 0.93 and (await sizes())[wall][0] < 101 and await pg.evaluate(COLLIDE) == 0, f'照着实物图拼：轮廓重合 {fit:.2f}，侧壁还是弯的，零穿透（{await note()}）')
        await pg.screenshot(path=os.path.join(OUT, 'bend1_photo_done.png'))

        # ---- 一键造物 → 圆角盒子
        await pg.click('#stage-bar [data-stage=design]')
        await pg.wait_for_selector('#sk-host:not(.hidden)', timeout=20000)
        await pg.wait_for_timeout(800)
        await pg.evaluate(f"(()=>{{const e={ED}; e.content.children.slice().forEach(c=>{{ if (c.data && c.data.mode) c.remove(); }}); e.sel.clear(); e.commit('清空');}})()")
        await pg.wait_for_timeout(600)
        await pg.evaluate(f"{ED}.setTool('make')")
        await pg.wait_for_timeout(150)
        await pg.click('#sk-host [data-mkind=rbox]')
        await pg.wait_for_timeout(150)
        await pg.click('#sk-host [data-mkgo]')
        await pg.wait_for_timeout(2500)
        await pg.click('.sk-back')
        await pg.wait_for_timeout(2500)
        await pg.click('#parts-panel [data-k=flat]')
        await pg.wait_for_timeout(500)
        msg = await pg.evaluate(f'{D}.freeAutoAssemble()')
        await pg.wait_for_timeout(1200)
        st = await pg.evaluate(f"(()=>{{const W={D}.W; return {{n:W.model.parts.length, poses:Object.keys(W.project.poses||{{}}).length, bends:Object.keys(W.project.bends||{{}}).length}};}})()")
        check(st == {'n': 3, 'poses': 3, 'bends': 1} and await pg.evaluate(COLLIDE) == 0, f'一键造物的圆角盒子：{st}，零穿透（{msg}）')
        await pg.screenshot(path=os.path.join(OUT, 'bend1_make.png'))
        check(not k.errs, f'界面没有报错（{k.errs[:2]}）')
        await b.close()
    print('PASS bend1：活铰链板沿圆角弯起来——快速建模、装配顺序、放进设计、保存 / 打开、平铺、自动拼装、照片、一键造物' if good else 'FAIL bend1')
    sys.exit(0 if good else 1)


asyncio.run(main())
