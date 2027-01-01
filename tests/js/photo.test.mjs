// 照着实物图拼（web/photo-match.js）：抠图、认角度、挑拼法、镜像换算。运行：node tests/js/photo.test.mjs
import assert from 'node:assert/strict';
import { applyView, matchPhoto, photoCamera, readPhoto, renderView, segment } from '../../web/photo-match.js';
import { fakePhoto } from '../../scripts/assembly_lab/photo_exam.mjs';

const t = 3;
const rect = (w, h) => ({ outer: [[0, 0], [w, 0], [w, h], [0, h]], holes: [] });
// 一个小架子：底板、背板、左侧板（右边敞开，所以左右不对称），隔板高 14 或者 32：两种拼法一样卡得上，看照片才分得出来
const plates = { base: rect(100, 60), back: rect(100, 50), side: rect(60, 50), shelf: rect(97, 40) };
plates.back.holes = [[[70, 35], [85, 35], [85, 45], [70, 45]]];
const shelf = (z) => ({
  base: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
  back: [1, 0, 0, 0, 0, 0, 1, 0, 0, -1, 0, 0, 0, 60, 3, 1],
  side: [0, 1, 0, 0, 0, 0, 1, 0, 1, 0, 0, 0, 0, -3, 3, 1],
  shelf: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 3, 17, z, 1],
});
const cands = [{ pose: shelf(14), cost: 0 }, { pose: shelf(32), cost: 0 }];
const det = (m) => m[0] * (m[5] * m[10] - m[6] * m[9]) - m[4] * (m[1] * m[10] - m[2] * m[9]) + m[8] * (m[1] * m[6] - m[2] * m[5]);

let right = 0, n = 0;
for (let seed = 1; seed <= 6; seed++) {
  const real = seed % 2;
  const img = fakePhoto({ plates, cands, t, real }, seed);
  const s = segment(img.data, img.w, img.h);
  assert.ok(s && s.plain && s.part > 0.03 && s.part < 0.7, `第 ${seed} 张抠不出来`);
  const photo = readPhoto(img.data, img.w, img.h);
  const r = await matchPhoto(photo, plates, cands, t);
  const best = r.order[0];
  n++;
  right += best.k === real;
  assert.ok(r.fit > 0.95, `第 ${seed} 张轮廓只重合 ${r.fit}`);
  // 转正（需要时镜像）以后还是刚体；换算过的角度画出来和照片里的轮廓一样
  const pose = applyView(cands[best.k].pose, best.up, best.mirror, t);
  Object.values(pose).forEach((m) => assert.ok(Math.abs(det(m) - 1) < 1e-9, '应该是刚体变换，不能把板照成镜像'));
  const N = photo.levels[0][2].N, v = renderView(plates, pose, t, photoCamera(best), N), mask = photo.levels[0][2].mask;
  let a = 0, b = 0;
  for (let i = 0; i < N * N; i++) { const q = v.id[i] >= 0 ? 1 : 0; a += q & mask[i]; b += q | mask[i]; }
  assert.ok(a / b > 0.95, `第 ${seed} 张：换算后的角度画出来轮廓只重合 ${(a / b).toFixed(2)}`);
}
assert.ok(right === n, `挑对 ${right} / ${n}`);

// 空白照片、全是一个颜色：抠不出东西，不能瞎认
const blank = new Uint8ClampedArray(200 * 150 * 4).fill(200);
assert.equal(readPhoto(blank, 200, 150), null);

console.log(`PASS photo：${n} 张仿真照片全部挑对、角度认对；镜像换算后还是刚体；空白照片说抠不出来`);
