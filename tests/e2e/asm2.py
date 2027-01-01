"""D 线：通用自动装配在真实界面里的样子。
快速建模：BirdHouse 7 块全拼上 →「▶ 装配顺序」一步步演示（只显示装到这一步的板）→ 停止后全部恢复；
ZBeam 有两种拼法都卡得上 →「🔀 换一种拼法」换到第 2 种、再换回来，两种都零穿透；
自由设计：TwoPiece 放进设计（画板里没有「卡榫」配对）→ 平铺 →「按卡榫自动拼装」10 块都拼上、零穿透；
网上别的软件常见的画法（自己画的指接盒子，不带任何卡榫记录）也能拼；
拼不了时说清原因：齿轮 → 说「没找到能互相对上的卡榫」；图纸按 4 mm 画、板厚设 3 mm → 说「改成 4」。带断言。"""
import asyncio, os, sys
from playwright.async_api import async_playwright
OUT = os.environ.get('E2E_OUT', '/tmp/seedboxes-e2e/')
D = 'window.__seedDebug'
COLLIDE = f"""(async()=>{{const W={D}.W; const ids=W.model.parts.filter(q=>q.id!=='reference').map(q=>q.id); const P=W.project.poses||{{}};
  const r=await window.pywebview.api.check_pose(W.model.token, P, ids, W.project.sketches||{{}}); return Object.values(r.report).reduce((s,v)=>s+v.collide.length,0);}})()"""
# 一个五面指接盒子的图纸：只有轮廓线，没有任何卡榫记录（等于从别的软件导入）。返回画板用的图形
BOX = """(t)=>{ const w=90,d=60,h=40, seg=10;
  const teeth=(L,out,first)=>{const n=Math.max(3,Math.floor(L/seg)|1), q=[]; for(let i=0;i<n;i++){const up=(i%2===0)===first; q.push([L*i/n, up?out:0],[L*(i+1)/n, up?out:0]);} return q;};
  const panel=(a,b,es)=>{const S=[[0,0,1,0,a],[a,0,0,1,b],[a,b,-1,0,a],[0,b,0,-1,b]], pts=[];
    S.forEach(([ox,oy,dx,dy,L],k)=>{(es[k]?teeth(L,t,es[k]==='a'):[[0,0],[L,0]]).forEach(([s,o])=>pts.push([ox+dx*s+dy*o, oy+dy*s-dx*o]));}); return pts;};
  const wi=w-2*t, di=d-2*t, hi=h-t;
  return [panel(wi,di,['a','a','a','a']), panel(wi,hi,['b','a',null,'a']), panel(wi,hi,['b','a',null,'a']), panel(di,hi,['b','b',null,'b']), panel(di,hi,['b','b',null,'b'])]; }"""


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

        async def quick(name):
            await pg.evaluate(f"window.SeedApp.select('{name}')")
            await pg.wait_for_function(f"{D}.W.name === '{name}'", timeout=30000)
            await pg.click('#tab-3d')
            await pg.wait_for_function(f"{D}.W.model && {D}.W.name === '{name}' && !{D}.W.stale && {D}.view && {D}.view.objects.size > 0", timeout=40000)
            await pg.wait_for_timeout(1200)
        note = lambda: pg.evaluate("document.querySelector('#view3d-note').textContent")          # noqa: E731

        # ---- 装配顺序
        await quick('BirdHouse')
        n = await pg.evaluate(f"{D}.W.model.placed")
        check(n == 7, f'BirdHouse 拼上 {n} / 7 块')
        check(await pg.evaluate(COLLIDE) == 0, 'BirdHouse 零穿透')
        await pg.click('#parts-panel [data-asm=steps]')
        await pg.wait_for_selector('#parts-panel .asm-steps li', timeout=20000)
        steps = await pg.evaluate("[...document.querySelectorAll('#parts-panel .asm-steps li')].map(q=>q.textContent)")
        check(len(steps) == 7 and steps[0].startswith('先放「底板」') and all('装进去' in s for s in steps[1:]), f'装配顺序 7 步，从底板开始（{steps[:3]}…）')
        await pg.click('#parts-panel .asm-steps li:nth-child(3)')
        await pg.wait_for_timeout(1300)
        seen = await pg.evaluate(f"[...{D}.view.objects.values()].filter(o=>o.group.visible).length")
        check(seen == 3 and '第 3 步' in await note(), f'点第 3 步：3D 里只显示装到这一步的 {seen} 块板，提示「{(await note())[:30]}」')
        await pg.screenshot(path=OUT + 'asm2_steps.png')
        await pg.click('#parts-panel [data-asm=steps]')
        await pg.wait_for_timeout(300)
        st = await pg.evaluate(f"(()=>{{const W={D}.W, v={D}.view; return [[...v.objects.values()].every(o=>o.group.visible), !W.steps, W.model.parts.every(q=>{{const o=v.objects.get(q.id); return !o || q.matrix.every((x,i)=>Math.abs(x-o.group.matrix.elements[i])<1e-3);}})];}})()")
        check(all(st), f'停止演示：板全部显示、回到原位（{st}）')

        # ---- 换一种拼法
        await quick('ZBeam')
        lab = lambda: pg.evaluate("(document.querySelector('#parts-panel [data-asm=next]')||{}).textContent||''")      # noqa: E731
        check('1/2' in await lab() and '2 种拼法都卡得上' in await note(), f'ZBeam 有两种拼法，按钮和提示都说了（{await lab()}）')
        c0 = await pg.evaluate(f"JSON.stringify([...{D}.view.objects].map(([k,o])=>[k,o.group.matrix.elements.slice(12,15).map(Math.round)]))")
        await pg.click('#parts-panel [data-asm=next]')
        await pg.wait_for_timeout(900)
        c1 = await pg.evaluate(f"JSON.stringify([...{D}.view.objects].map(([k,o])=>[k,o.group.matrix.elements.slice(12,15).map(Math.round)]))")
        check(c1 != c0 and '2/2' in await lab() and await pg.evaluate(COLLIDE) == 0, '换到第 2 种拼法：板的位置变了，零穿透')
        await pg.screenshot(path=OUT + 'asm2_variant.png')
        await pg.click('#parts-panel [data-asm=next]')
        await pg.wait_for_timeout(900)
        c2 = await pg.evaluate(f"JSON.stringify([...{D}.view.objects].map(([k,o])=>[k,o.group.matrix.elements.slice(12,15).map(Math.round)]))")
        check(c2 == c0 and '1/2' in await lab(), '再换一次：回到第 1 种')

        # ---- 放进设计：没有「卡榫」配对的板也能自动拼
        await quick('TwoPiece')
        await pg.click('#btn-to-design')
        await pg.wait_for_selector('#sk-host:not(.hidden)', timeout=30000)
        await pg.wait_for_timeout(2500)
        await pg.click('.sk-back')
        await pg.wait_for_timeout(2500)
        await pg.click('#parts-panel [data-k=flat]')
        await pg.wait_for_timeout(800)
        check(await pg.evaluate(f"Object.keys({D}.W.project.poses||{{}}).length") == 0, 'TwoPiece 放进设计后先平铺')
        await pg.click('#parts-panel [data-k=auto]')
        await pg.wait_for_function(f"Object.keys({D}.W.project.poses||{{}}).length > 0", timeout=40000)
        await pg.wait_for_timeout(1200)
        k = await pg.evaluate(f"Object.keys({D}.W.project.poses).length")
        check(k == 10 and await pg.evaluate(COLLIDE) == 0, f'自由设计里自动拼装：{k} / 10 块都拼上，零穿透（{(await note())[:60]}）')
        await pg.screenshot(path=OUT + 'asm2_free.png')

        # ---- 只有轮廓线的图纸（等于从别的软件导入）
        async def draw(t_draw, items=None):
            await pg.click('#stage-bar [data-stage=design]')
            await pg.wait_for_selector('#sk-host:not(.hidden)', timeout=20000)
            await pg.wait_for_timeout(800)
            await pg.evaluate(f"""(()=>{{const e={D}.sketchEd; e.content.children.slice().forEach(c=>{{ if (c.data && c.data.mode) c.remove(); }}); e.sel.clear();
              const parts={items or f'({BOX})({t_draw})'}; let x=10; parts.forEach(pts=>{{const xs=pts.map(q=>q[0]), w=Math.max(...xs)-Math.min(...xs), x0=Math.min(...xs);
                e.addItem({{mode:'cut', paths:[{{closed:true, segs:pts.map(([a,b])=>[a-x0+x, b+60, 0,0,0,0])}}]}}); x+=w+12;}}); e.sel.clear(); e.commit('测试图纸');}})()""")
            await pg.wait_for_timeout(1500)
            await pg.click('.sk-back')
            await pg.wait_for_timeout(2500)
            await pg.click('#parts-panel [data-k=flat]')
            await pg.wait_for_timeout(500)
            await pg.click('#parts-panel [data-k=auto]')
            await pg.wait_for_timeout(5000)
        t = await pg.evaluate(f"{D}.W.model.thickness")
        await draw(t)
        k = await pg.evaluate(f"Object.keys({D}.W.project.poses||{{}}).length")
        check(k == 5 and await pg.evaluate(COLLIDE) == 0, f'只有轮廓线的五面盒子：{k} / 5 块都拼上，零穿透')
        await pg.screenshot(path=OUT + 'asm2_outline.png')

        # ---- 说清原因
        await draw(t + 1)
        msg = await note()
        check(f'{t + 1:g} mm' in msg and '材料厚度' in msg and await pg.evaluate(f"Object.keys({D}.W.project.poses||{{}}).length") == 0, f'图纸按 {t + 1:g} mm 画、板厚设 {t:g} mm：{msg}')
        gear = "[0,1].map(k=>Array.from({length:96},(_,i)=>{const r=(i%4<2)?30+k*8:26+k*8, a=i*Math.PI/48; return [40+r*Math.cos(a), 40+r*Math.sin(a)];}))"
        await draw(0, gear)
        msg = await note()
        check('没找到能互相对上的卡榫' in msg and '加工作业' in msg and '至少要有两块带卡榫的板' not in msg, f'齿轮：{msg}')
        check(not errs, f'界面没有报错（{errs[:2]}）')
        await b.close()
    print('PASS asm2：装配顺序、换一种拼法、没有卡榫记录的图纸自动拼装、拼不了说清原因' if ok else 'FAIL asm2')
    sys.exit(0 if ok else 1)

asyncio.run(main())
