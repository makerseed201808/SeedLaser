"""新放进画板的板不和已有的板叠在一起（用户 2027-01-02：「叠板这个问题会弄乱设计」）。

以前：找空位时不看画板上已经有什么，第二个模型正好压在第一个上面——两圈一样的轮廓套在一起，插孔全被认成小板（两个 ABox 10 块变 66 块）；
轮廓不是从 (0, 0) 开始的模型，单独放一个也会自己叠（HingeBox）；3D 里第二个模型也和第一个重合，互相穿透。
检查：① 两个 ABox 放进同一个设计；② HingeBox 单独放；③ 画板上有挪过的板、转过角度的板、不在板里的雕刻时放模型、新建板件、做副本；
④ 圆角盒（弯板）旁边再放一个。每次都看：外框两两不叠、去 3D 再回来板数不变、孔还在原来的板上、原来的板一动不动、3D 零穿透。带断言。"""
import asyncio, json, os, sys
from playwright.async_api import async_playwright
OUT = os.environ.get('E2E_OUT', '/tmp/seedboxes-e2e/')
D = 'window.__seedDebug'
# 项目里每块板：名字、图形个数、画板上的外框（按轮廓的点算，含转过的角度）、位置、3D 位置
PARTS = f"""(()=>{{const P={D}.W.project; return (P.free.parts||[]).map(p=>{{const sk=P.sketches[p.id], a=(p.sa||0)*Math.PI/180, c=Math.cos(a), s=Math.sin(a);
  let b=[1e9,1e9,-1e9,-1e9]; sk.items.forEach(it=>it.paths.forEach(q=>q.segs.forEach(g=>{{const x=g[0]*c-g[1]*s+p.sx, y=g[0]*s+g[1]*c+p.sy; b=[Math.min(b[0],x),Math.min(b[1],y),Math.max(b[2],x),Math.max(b[3],y)];}})));
  return {{id:p.id, name:p.name, n:sk.items.length, box:b, at:[p.sx,p.sy,p.sa||0], pose:(P.poses||{{}})[p.id]||null}};}});}})()"""
COLLIDE = f"""(async()=>{{const W={D}.W; const ids=W.model.parts.filter(q=>q.id!=='reference').map(q=>q.id);
  const r=await window.pywebview.api.check_pose(W.model.token, W.project.poses||{{}}, ids, W.project.sketches||{{}}, W.project.bends||{{}}); return Object.values(r.report).reduce((s,v)=>s+v.collide.length,0);}})()"""


def overlaps(ps, gap=0.0):
    """外框叠在一起的板（gap：离得比这还近也算）"""
    out = []
    for i, p in enumerate(ps):
        for q in ps[:i]:
            a, b = p['box'], q['box']
            if min(a[2], b[2]) - max(a[0], b[0]) > 0.01 - gap and min(a[3], b[3]) - max(a[1], b[1]) > 0.01 - gap:
                out.append((q['name'], p['name']))
    return out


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

        async def put(name, new):
            """快速建模选模型 →「放进新设计」/「放进（当前设计）」，停在二维画板"""
            await pg.evaluate(f"window.SeedApp.select('{name}')")
            await pg.wait_for_function(f"{D}.W.name === '{name}'", timeout=30000)
            await pg.wait_for_timeout(1200)
            if await pg.evaluate("document.querySelector('#tab-3d').offsetParent !== null"):
                await pg.click('#tab-3d')
            await pg.wait_for_function(f"{D}.W.model && {D}.W.name === '{name}' && !{D}.W.stale && {D}.view && {D}.view.objects.size > 0", timeout=60000)
            fresh = new and await pg.evaluate("!document.querySelector('#btn-to-new').classList.contains('hidden')")
            await pg.click('#btn-to-new' if fresh else '#btn-to-design')
            await pg.wait_for_selector('#sk-host:not(.hidden)', timeout=30000)
            await pg.wait_for_timeout(2500)

        async def to_3d():
            await pg.click('.sk-back')
            await pg.wait_for_function(f"{D}.W.model && {D}.W.model.free && !{D}.W.stale && document.querySelector('#sk-host').classList.contains('hidden')", timeout=30000)
            await pg.wait_for_timeout(1800)

        async def to_2d():
            await pg.click('#stage-bar [data-stage=design]')
            await pg.wait_for_selector('#sk-host:not(.hidden)', timeout=20000)
            await pg.wait_for_timeout(1200)

        async def same(before, label):
            """去 3D（画板内容写回项目）以后：板数、每块板的图形个数不变，外框不叠"""
            await to_3d()
            now = await pg.evaluate(PARTS)
            check(len(now) == len(before) and sorted((q['id'], q['n']) for q in now) == sorted((q['id'], q['n']) for q in before),
                  f'{label}：去 3D 以后还是 {len(before)} 块板（{len(now)}），孔都在原来的板上')
            check(not overlaps(now, 5), f'{label}：画板上的板两两分开（{overlaps(now, 5)[:3]}）')
            return now

        def still(old, now, label):
            new = {q['id']: q for q in now}
            check(all(new.get(q['id']) and new[q['id']]['at'] == q['at'] and new[q['id']]['pose'] == q['pose'] for q in old), f'{label}：原来的 {len(old)} 块板一动不动（画板位置、3D 位置）')

        # ---- ① 两个 ABox
        await put('ABox', True)
        one = await same(await pg.evaluate(PARTS), '第 1 个 ABox')
        await put('ABox', False)
        two = await pg.evaluate(PARTS)
        check(len(two) == 10, f'第 2 个 ABox 放进同一个设计：{len(two)} 块')
        await pg.screenshot(path=OUT + 'place1_two_2d.png')
        two = await same(two, '两个 ABox')
        still(one, two, '两个 ABox')
        check(await pg.evaluate(COLLIDE) == 0, '两个 ABox：3D 里并排摆，零穿透')
        st = await pg.evaluate(f"Object.values({D}.W.connStates||{{}}).map(s=>s.state)")
        check(len(st) == 16 and all(s == 'ok' for s in st), f'两个 ABox：16 对卡榫 3D 检查全部 ✓（{len(st)} 对）')
        await pg.screenshot(path=OUT + 'place1_two_3d.png')

        # ---- ② 轮廓不从 (0, 0) 开始的模型，单独放
        for name in ('HingeBox', 'StackableBin'):
            await put(name, True)
            await same(await pg.evaluate(PARTS), name)

        # ---- ③ 画板上有挪过的板、转过的板、不在板里的雕刻
        await put('ClosedBox', True)
        await pg.evaluate(f"""(()=>{{const e={D}.sketchEd; e.content.children.slice().forEach(c=>{{ if (c.data && c.data.mode) c.remove(); }});
          const box=(x,y,w,h,mode)=>e.addItem({{mode, paths:[{{closed:true, segs:[[x,y],[x+w,y],[x+w,y+h],[x,y+h]].map(q=>[...q,0,0,0,0])}}]}});
          box(60,200,90,60,'cut'); const r=box(230,190,80,50,'cut'); r.rotate(30); box(10,120,40,20,'engrave'); e.sel.clear(); e.commit('测试：三样东西');}})()""")
        await pg.wait_for_timeout(1500)
        hand = await same(await pg.evaluate(PARTS), '手画的两块板')
        loose0 = await pg.evaluate(f"JSON.stringify({D}.W.project.free.loose||[])")
        check(len(hand) == 2 and len(json.loads(loose0)) == 1, f'手画：{len(hand)} 块板 + {len(json.loads(loose0))} 个不在板里的雕刻')
        await put('ClosedBox', False)
        now = await pg.evaluate(PARTS)
        await pg.screenshot(path=OUT + 'place1_hand_2d.png')
        now = await same(now, '手画的板 + ClosedBox')
        check(len(now) == 8, f'手画的板 + ClosedBox：{len(now)} 块')
        still(hand, now, '手画的板 + ClosedBox')
        check(await pg.evaluate(f"JSON.stringify({D}.W.project.free.loose||[])") == loose0, '不在板里的雕刻还在原处，没有被新板盖住收走')
        check(await pg.evaluate(COLLIDE) == 0, '手画的板 + ClosedBox：3D 零穿透')
        # 新建板件、做副本
        n0 = len(now)
        await pg.evaluate(f"{D}.freeAdd(100, 60, false)")
        await pg.wait_for_timeout(1500)
        await pg.evaluate(f"(async()=>{{const P={D}.W.project, q=P.free.parts.find(x=>x.id==={json.dumps(hand[1]['id'])}); await {D}.freeAdd(q.w, q.h, false, q.name+' 副本', JSON.parse(JSON.stringify(P.sketches[q.id])));}})()")
        await pg.wait_for_timeout(1500)
        await to_2d()
        now2 = await pg.evaluate(PARTS)
        check(len(now2) == n0 + 2, f'新建板件 + 副本：{len(now2)} 块')
        now2 = await same(now2, '新建板件 + 副本')
        still(now, now2, '新建板件 + 副本')

        # ---- ④ 弯板旁边再放一个（弯起来的侧壁摊平有 340 mm 长，3D 里按弯好的样子让开）
        await put('RoundedBox', True)
        one = await same(await pg.evaluate(PARTS), 'RoundedBox')
        await put('RoundedBox', False)
        two = await same(await pg.evaluate(PARTS), '两个 RoundedBox')
        still(one, two, '两个 RoundedBox')
        check(len(two) == 6 and await pg.evaluate(COLLIDE) == 0, '两个 RoundedBox：3D 并排，零穿透')
        xs = [q['pose'][12] for q in two]
        check(max(xs) - min(xs) < 300, f'两个 RoundedBox 挨着摆，没有隔得老远（{max(xs) - min(xs):.0f} mm）')
        await pg.screenshot(path=OUT + 'place1_bend_3d.png')
        check(not errs, f'界面没有报错（{errs[:2]}）')
        await b.close()
    print('PASS place1：新放进画板的板避开已有的板和图形，板数和孔不变，原来的板不动，3D 并排零穿透' if ok else 'FAIL place1')
    sys.exit(0 if ok else 1)

asyncio.run(main())
