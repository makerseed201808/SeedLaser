// node tests/js/place.test.mjs —— 新板在二维画板上找空位（web/sheet-place.js，纯函数）
import assert from 'node:assert/strict';
import { itemsBox, placeOnSheet } from '../../web/sheet-place.js';

let n = 0;
const t = (name, fn) => { fn(); n++; console.log('ok', name); };
const S = { w: 400, h: 300 };
const boxes = (at, sizes) => at.map(([x, y], i) => [x, y, x + sizes[i][0], y + sizes[i][1]]);
// 两个外框离得不到 gap（四个方向都不够远）
const near = (a, b, gap) => a[0] < b[2] + gap - 1e-6 && b[0] < a[2] + gap - 1e-6 && a[1] < b[3] + gap - 1e-6 && b[1] < a[3] + gap - 1e-6;

t('空画板：从左上角一行一行排（和以前一样）', () => {
  const sizes = [[100, 60], [100, 80], [150, 50], [100, 60], [380, 20]];
  assert.deepEqual(placeOnSheet(S, [], sizes), [[10, 230], [120, 210], [230, 240], [10, 140], [10, 110]]);
});

t('避开已有的：左上角被占 → 放到它右边；整行被占 → 放到下面', () => {
  assert.deepEqual(placeOnSheet(S, [[10, 230, 110, 290]], [[100, 60]]), [[120, 230]]);
  assert.deepEqual(placeOnSheet(S, [[10, 230, 395, 290]], [[100, 60]]), [[10, 160]]);
});

t('比材料还宽的板、宽高是 0 的板也能放，不会卡住', () => {
  const at = placeOnSheet(S, [[0, 0, 400, 300]], [[500, 50], [0, 0], [395, 0], [395, 10], [30, 30]]);
  assert.equal(at.length, 5);
  assert.ok(at.flat().every(Number.isFinite));
});

t('随机 3000 次：新板互不相叠、不碰已有的，间距都够 10 mm', () => {
  let seed = 7;
  const rnd = (a, b) => { seed = (seed * 1103515245 + 12345) % 2147483648; return a + (b - a) * seed / 2147483648; };
  for (let k = 0; k < 3000; k++) {
    const taken = Array.from({ length: Math.floor(rnd(0, 9)) }, () => { const x = rnd(-60, 380), y = rnd(-200, 290); return [x, y, x + rnd(0, 200), y + rnd(0, 200)]; });
    const sizes = Array.from({ length: 1 + Math.floor(rnd(0, 12)) }, () => [rnd(1, k % 5 ? 150 : 450), rnd(1, 150)]);
    const now = boxes(placeOnSheet(S, taken, sizes), sizes);
    now.forEach((a, i) => {
      taken.forEach((b) => assert.ok(!near(a, b, 10), `第 ${k} 次：压到已有的`));
      now.slice(0, i).forEach((b) => assert.ok(!near(a, b, 10), `第 ${k} 次：新板互相叠`));
    });
  }
});

t('外框：包括孔和曲线的控制点；没有图形时是 null', () => {
  assert.deepEqual(itemsBox([{ paths: [{ segs: [[-3, 0, 0, 0, 0, 5], [50, 40, -2, 8, 0, 0]] }] }, { text: {} }]), [-3, 0, 50, 48]);
  assert.equal(itemsBox([]), null);
  assert.equal(itemsBox(undefined), null);
});

console.log(`PASS place.test：${n} 项（空画板排法不变、避开已有的、随机 3000 次不相叠）`);
