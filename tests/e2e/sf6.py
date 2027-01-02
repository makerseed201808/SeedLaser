"""3D 编辑器导入板件时丢板（用户 2027-01-02 真机：WallStairs 打开 3D 编辑器只剩 5 块，提示「顶板、层板 1、纵隔板 2、左侧板
在 3D 编辑器里被删掉了」，其实没删）。

原因在 SketchForge：每导入一块板是「当前列表 + 新板」整个换掉，它的「当前列表」在界面重画后又被重画时的旧状态覆盖，
连续导入时刚导入的板会被冲掉。这个时序在测试用的 Chromium 里很难撞上（慢的 WKWebView 上才常见），
所以这里用测试钩子 SF.onImported 在导入时把第 2、4、6 块板从编辑器里拿掉，模拟被冲掉；再塞一块不在清单里的旧板，模拟删掉又回来的。
要求：打开后编辑器里正好 9 块板、和板件清单一一对应；关掉时不报「被删掉了」；「一键装配」后也一样。"""
import asyncio, os, sys
from playwright.async_api import async_playwright
OUT = os.environ.get('E2E_OUT', '/tmp/seedboxes-e2e/')
D = 'window.__seedDebug'

HOOK = f"""(()=>{{ let n = 0; const SF = {D}.SF;
  SF.onImported = async (id) => {{
    n++;
    if (n === 1) {{   // 多出一块旧板（不在清单里）
      await {D}.sfCommand('create_shape', {{ kind: 'box', width: 10, depth: 10, height: 10, x: 400, z: 400 }});
    }}
    if (n === 2 || n === 4 || n === 6) await {D}.sfCommand('delete_objects', {{ ids: [id] }});
    if (n >= 9) SF.onImported = null;
  }};
}})()"""

SCENE = f"""(async()=>{{ const s = await {D}.sfCommand('get_scene'); const ids = (s.shapes || s.objects || []).map(o => o.id);
  const pids = ids.map(id => ({D}.SF.map.get(id) || {{}}).pid);
  return {{ n: ids.length, mapped: pids.filter(Boolean).length, uniq: new Set(pids.filter(Boolean)).size, map: {D}.SF.map.size }}; }})()"""


async def main():
    os.makedirs(OUT, exist_ok=True)
    ok = True
    def check(c, m):
        nonlocal ok
        print(('ok ' if c else 'FAIL ') + m); ok = ok and bool(c)
    async with async_playwright() as p:
        b = await p.chromium.launch(args=['--use-gl=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'])
        pg = await b.new_page(viewport={'width': 1500, 'height': 900})
        errs = []
        pg.on('pageerror', lambda e: errs.append(str(e)))
        await pg.add_init_script("localStorage.setItem('seedboxes.skTour','1')")
        await pg.goto(os.environ.get('SEEDBOXES_URL', 'http://127.0.0.1:8765') + '/index.html?dev=1')
        await pg.wait_for_function("document.querySelectorAll('.gen-item').length>0", timeout=60000)
        await pg.evaluate("window.SeedApp.select('WallStairs')")
        await pg.wait_for_function(f"{D}.W.name === 'WallStairs'", timeout=30000)
        await pg.click('#tab-3d')
        await pg.wait_for_function(f"{D}.W.model && !{D}.W.stale && {D}.view && {D}.view.objects.size > 0", timeout=60000)
        want = await pg.evaluate(f"{D}.W.model.parts.filter(p => p.id !== 'reference').length")
        await pg.evaluate(HOOK)
        await pg.evaluate(f"{D}.openSketchForge()")
        await pg.wait_for_function(f"{D}.SF.open && document.querySelector('#sf-host .sf-bar') && document.querySelector('#sf-loading').classList.contains('hidden')", timeout=90000)
        await pg.wait_for_timeout(1500)
        s = await pg.evaluate(SCENE)
        check(s['n'] == want and s['mapped'] == want and s['uniq'] == want and s['map'] == want, f"打开后编辑器里 {s['n']} 个对象，对应板件 {s['uniq']} 块（应为 {want}）")
        await pg.screenshot(path=OUT + 'sf6_open.png')
        await pg.evaluate(f"{D}.closeSketchForge()"); await pg.wait_for_timeout(1500)
        note = await pg.evaluate("document.querySelector('#view3d-note').textContent")
        check('被删掉了' not in note, f"关掉时不报「被删掉了」（{note[:40]}）")
        # 再开一次，点「一键装配」（也是重新导入全部板）：同样模拟丢板
        await pg.evaluate(f"{D}.openSketchForge()"); await pg.wait_for_timeout(2500)
        await pg.evaluate(HOOK)
        await pg.click('#sf-host [data-sf=assemble]')
        await pg.wait_for_function(f"!{D}.SF.onImported", timeout=60000)
        await pg.wait_for_timeout(2500)
        s = await pg.evaluate(SCENE)
        check(s['n'] == want and s['uniq'] == want, f"一键装配后编辑器里 {s['n']} 个对象，对应板件 {s['uniq']} 块（应为 {want}）")
        await pg.evaluate(f"{D}.closeSketchForge()"); await pg.wait_for_timeout(1500)
        note = await pg.evaluate("document.querySelector('#view3d-note').textContent")
        check('被删掉了' not in note, "一键装配后关掉也不报「被删掉了」")
        check(not errs, f"界面没有报错 {errs[:2]}")
        await b.close()
    print('PASS sf6：3D 编辑器导入时丢的板会补回、多出来的旧板会删掉，一键装配后也是全套板' if ok else 'FAIL sf6')
    sys.exit(0 if ok else 1)

asyncio.run(main())
