"""照着实物图拼：一套图纸有几种拼法都卡得上，给一张成品照片，拼成照片里的那一种，3D 转到拍照的角度。

「照片」用软件自己的 3D 画面截图（已知是哪种拼法、哪个角度），所以能核对认得对不对；真照片的效果不在这里验。
"""
import asyncio
import base64
import os
import sys

from _kit import *

# 每两块板中心的距离：和摆在哪、转到哪个方向、是不是镜像都无关，用来判断两次拼的是不是同一个东西
SIG = '''((poses) => { const P = window.__seedDebug.W.model.parts.filter((p) => poses[p.id]); const c = P.map((p) => { const m = poses[p.id]; const [x0, y0, x1, y1] = p.bbox;
  const x = (x0 + x1) / 2, y = (y0 + y1) / 2, z = 1.5; return [0, 1, 2].map((r) => m[r] * x + m[4 + r] * y + m[8 + r] * z + m[12 + r]); });
  const out = []; for (let i = 0; i < c.length; i++) for (let j = i + 1; j < c.length; j++) out.push(Math.hypot(c[i][0] - c[j][0], c[i][1] - c[j][1], c[i][2] - c[j][2])); return out; })'''
# 带一块竖隔板的开口盒子：隔板离左边 30、离右边 60；右侧板上有个方窗。隔板靠哪边、方窗在哪边，光看轮廓都卡得上
SHEET = '''(t) => { const w = 90 + 2 * t, d = 60, h = 45, seg = 10;
  const teeth = (L, out, first) => { const n = Math.max(3, Math.floor(L / seg) | 1), q = []; for (let i = 0; i < n; i++) { const up = (i % 2 === 0) === first; q.push([L * i / n, up ? out : 0], [L * (i + 1) / n, up ? out : 0]); } return q; };
  const panel = (a, b, es) => { const S = [[0, 0, 1, 0, a], [a, 0, 0, 1, b], [a, b, -1, 0, a], [0, b, 0, -1, b]], pts = [];
    S.forEach(([ox, oy, dx, dy, L], k) => { (es[k] ? teeth(L, t, es[k] === 'a') : [[0, 0], [L, 0]]).forEach(([s, o]) => pts.push([ox + dx * s + dy * o, oy + dy * s - dx * o])); }); return pts; };
  const wi = w - 2 * t, di = d - 2 * t, hi = h - t, R = (x, y, a, b) => [[x, y], [x + a, y], [x + a, y + b], [x, y + b]];
  const slot = [12, 26].map((y) => R(30, y, t, 8));          // 前板、后板上给隔板留的两个插孔
  const wall = panel(wi, hi, ['b', 'a', null, 'a']);
  const mid = (() => { const q = [[0, 0], [di, 0]]; [[12, 20], [26, 34]].forEach(([a, b]) => q.push([di, a], [di + t, a], [di + t, b], [di, b])); q.push([di, hi], [0, hi]); [[34, 26], [20, 12]].forEach(([a, b]) => q.push([0, a], [-t, a], [-t, b], [0, b])); return q; })();
  return [[panel(wi, di, ['a', 'a', 'a', 'a'])], [wall, ...slot], [wall, ...slot], [panel(di, hi, ['b', 'b', null, 'b']), R(16, 14, 22, 16)], [panel(di, hi, ['b', 'b', null, 'b'])], [mid]]; }'''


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
        await k.open()
        t = await pg.evaluate(f'{D}.W.model ? {D}.W.model.thickness : 3')
        await pg.evaluate(f'''(() => {{ const e = {ED}; let x = 10; ({SHEET})({t}).forEach((rings) => {{ const xs = rings[0].map((q) => q[0]), x0 = Math.min(...xs), w = Math.max(...xs) - x0;
          rings.forEach((r) => e.addItem({{ mode: 'cut', paths: [{{ closed: true, segs: r.map(([a, c]) => [a - x0 + x, c + 60, 0, 0, 0, 0]) }}] }})); x += w + 12; }}); e.sel.clear(); e.commit('测试图纸'); }})()''')
        await pg.wait_for_timeout(1500)
        await pg.click('.sk-back')
        await pg.wait_for_timeout(2500)
        msg = await pg.evaluate(f'{D}.freeAutoAssemble()')
        n = await pg.evaluate(f'(({D}.W.asm || {{ list: [] }}).list.length)')
        check(n >= 2 and await pg.evaluate(f'Object.keys({D}.W.project.poses).length') == 6, f'6 块都拼上，光看卡榫有 {n} 种拼法（{msg}）')

        gap = await pg.evaluate(f'(() => {{ const L = {D}.W.asm.list.map((q) => {SIG}(q)); return L.map((a) => L.map((b) => Math.round(Math.max(...a.map((v, i) => Math.abs(v - b[i])))))); }})()')
        print('   几种拼法之间差多少 mm：', gap)
        # 轮流拿每一种拼法当「实物」，从不同角度截图当照片，再从头照着照片拼
        angles = [(-62, 28), (38, 40), (-118, 24), (-40, 52)]
        right = 0
        for i, (az, el) in enumerate(angles):
            await pg.evaluate(f'{D}.freeAutoAssemble()')
            want = await pg.evaluate(f'''(async () => {{ const S = {D}, v = S.view, q = S.W.asm.list[{i} % S.W.asm.list.length]; S.applyPoses({{ ...q }}); v.lookFrom({az}, {el});
              await new Promise((r) => setTimeout(r, 900)); v.grid.visible = false; v.renderer.render(v.scene, v.camera); const png = v.renderer.domElement.toDataURL('image/png'); v.grid.visible = true; return {{ png, sig: {SIG}(q) }}; }})()''')
            shot = os.path.join(OUT, f'photo1_{i}.png')
            with open(shot, 'wb') as f:
                f.write(base64.b64decode(want['png'].split(',')[1]))
            await pg.evaluate(f'{D}.freeAutoAssemble()')                                 # 先回到默认的那种
            async with pg.expect_file_chooser() as fc:
                await pg.click('#parts-panel [data-k=photo]')
            await (await fc.value).set_files(shot)
            try:
                await pg.wait_for_function(f'{D}.W.asm && {D}.W.asm.photo', timeout=90000)
            except Exception:
                check(False, '照着照片拼没有结果：' + await pg.evaluate("document.querySelector('#view3d-note').textContent") + str(k.errs[:2]))
                await pg.screenshot(path=os.path.join(OUT, 'photo1_bad.png'))
                break
            await pg.wait_for_timeout(600)
            got = await pg.evaluate(f'''(() => {{ const S = {D}, W = S.W, v = S.view, a = v.camera.position.clone().sub(v.controls.target); return {{ sig: {SIG}(W.project.poses), lead: W.asm.photo.lead, fit: W.asm.photo.fit, ms: W.asm.photo.ms,
              note: document.querySelector('#view3d-note').textContent, el: Math.asin(a.y / a.length()) * 180 / Math.PI }}; }})()''')
            off = max(abs(x - y) for x, y in zip(want['sig'], got['sig']))
            right += off < 1.0
            print(f'   角度 {az}, {el}：{"对" if off < 1 else "错"}（差 {off:.1f} mm），领先 {got["lead"]:.2f}，轮廓重合 {got["fit"]:.2f}，{got["ms"] / 1000:.1f} 秒，仰角认成 {got["el"]:.0f}；{got["note"]}')
            await pg.screenshot(path=os.path.join(OUT, f'photo1_{i}_done.png'))
            check(abs(got['el'] - el) < 6, f'3D 转到拍照的角度（仰角 {got["el"]:.0f}，拍的时候 {el}）')
        check(right == len(angles), f'照着照片拼成了照片里的那一种：{right} / {len(angles)}')
        check(await pg.evaluate("!!document.querySelector('#photo-ref img')"), '3D 旁边有照片小图可以对照')
        rep = await pg.evaluate(f"(async () => {{ const W = {D}.W; const r = await window.pywebview.api.check_pose(W.model.token, W.project.poses, Object.keys(W.project.poses), W.project.sketches || {{}}); return Object.values(r.report).reduce((s, v) => s + v.collide.length, 0); }})()")
        check(rep == 0, f'拼好的没有穿透（{rep}）')

        # 抠不出东西的照片：说清原因，已经拼好的不动
        before = await pg.evaluate(f'JSON.stringify({D}.W.project.poses)')
        blank = await pg.evaluate("(() => { const c = document.createElement('canvas'); c.width = 300; c.height = 200; const g = c.getContext('2d'); g.fillStyle = '#d8d8d8'; g.fillRect(0, 0, 300, 200); return c.toDataURL('image/png'); })()")
        shot = os.path.join(OUT, 'photo1_blank.png')
        with open(shot, 'wb') as f:
            f.write(base64.b64decode(blank.split(',')[1]))
        async with pg.expect_file_chooser() as fc:
            await pg.click('#parts-panel [data-k=photo]')
        await (await fc.value).set_files(shot)
        await pg.wait_for_timeout(1500)
        note = await pg.evaluate("document.querySelector('#view3d-note').textContent")
        check('抠不出来' in note and before == await pg.evaluate(f'JSON.stringify({D}.W.project.poses)'), f'空白照片：{note}')
        await pg.click('#photo-ref button')
        check(not await pg.evaluate("!!document.querySelector('#photo-ref')"), '小图能收起')

        # 和图纸不相干的照片：不按它乱摆，用卡榫自己摸索的结果，并且说明白
        other = await pg.evaluate("(() => { const c = document.createElement('canvas'); c.width = 400; c.height = 300; const g = c.getContext('2d'); g.fillStyle = '#eee'; g.fillRect(0, 0, 400, 300); g.fillStyle = '#a33'; "
                                  "g.beginPath(); for (let i = 0; i < 10; i++) { const r = i % 2 ? 40 : 110, a = i * Math.PI / 5; g.lineTo(200 + r * Math.sin(a), 150 - r * Math.cos(a)); } g.fill(); return c.toDataURL('image/png'); })()")
        shot = os.path.join(OUT, 'photo1_other.png')
        with open(shot, 'wb') as f:
            f.write(base64.b64decode(other.split(',')[1]))
        await pg.evaluate(f'(() => {{ {D}.W.asm = null; }})()')
        async with pg.expect_file_chooser() as fc:
            await pg.click('#parts-panel [data-k=photo]')
        await (await fc.value).set_files(shot)
        await pg.wait_for_function(f'{D}.W.asm && {D}.W.asm.photo', timeout=90000)
        await pg.wait_for_timeout(800)
        note = await pg.evaluate("document.querySelector('#view3d-note').textContent")
        n = await pg.evaluate(f'Object.keys({D}.W.project.poses).length')
        check('对不上' in note and '自己摸索' in note and n == 6, f'不相干的照片：{note}（{n} 块照样拼好）')
        check(not k.errs, f'界面没有报错（{k.errs[:2]}）')
        await b.close()
    print('PASS photo1：照着实物图拼——挑出照片里的那种拼法、转到拍照的角度、抠不出来说清原因' if good else 'FAIL photo1')
    sys.exit(0 if good else 1)


asyncio.run(main())
