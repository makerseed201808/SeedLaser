// node tests/js/bend.test.mjs —— 弯板（活铰链）弯起来的 3D 形状（web/bend3d.js，纯函数）
import assert from 'node:assert/strict';
import { Bend, bentSolid, bentEdges, bentFace, bentLines, bentFrame, flipBend } from '../../web/bend3d.js';

let n = 0;
const t = (name, fn) => { fn(); n++; console.log('ok', name); };
const close = (a, b, e = 1e-6) => a.every((v, i) => Math.abs(v - b[i]) < e);

// 一条 100 × 30 的板：0~40 硬、40~60 软（往上弯 90°）、60~100 硬。中面半径 r = 20 / (π/2)
const T = 3, L0 = 40, L1 = 60, R = (L1 - L0) / (Math.PI / 2), N = 12;
function strip(axis) {
  const s = [0], m = [];
  const frame = (x, a) => {                                  // 横截面 x 处：板厚中间在弧上，朝向转了 a
    const px = L0 + R * Math.sin(a), pz = T / 2 + R * (1 - Math.cos(a));
    const c = Math.cos(a), q = Math.sin(a);
    // 沿轴向 → (c, 0, s)，板厚方向 → (−s, 0, c)；板上 (x, y, T/2) → (px, y, pz)
    const M = [c, 0, q, 0, 0, 1, 0, 0, -q, 0, c, 0, px - c * x + q * T / 2, 0, pz - q * x - c * T / 2, 1];
    if (axis === 'y') return [M[4], M[5], M[6], 0, M[0], M[1], M[2], 0, -M[8], -M[9], -M[10], 0, M[8] * T + M[12], M[9] * T + M[13], M[10] * T + M[14], 1];
    return M;
  };
  m.push(frame(L0, 0));                                      // 硬段两头用同一个位置
  for (let k = 0; k <= N; k++) { const a = Math.PI / 2 * k / N; s.push(L0 + (L1 - L0) * k / N); m.push(frame(L0 + (L1 - L0) * k / N, a)); }
  s.push(100); m.push(frame(L1, Math.PI / 2));
  return { axis: axis === 'y' ? [0, 1] : [1, 0], s, m };
}
const rect = (x0, y0, x1, y1) => [[x0, y0], [x1, y0], [x1, y1], [x0, y1]];
const fan = (P) => P.slice(1, -1).map((_, i) => [P[0], P[i + 1], P[i + 2]]);

t('硬段不动、软段弯 90°、另一头立起来', () => {
  const B = new Bend(strip());
  assert.ok(close(B.put(10, 5, 1).p, [10, 5, 1]));
  const q = B.put(100, 0, T / 2);                            // 板头：水平方向停在弧的尽头，往上伸 40
  assert.ok(close(q.p, [L0 + R, 0, T / 2 + R + 40], 1e-6), q.p);
  assert.ok(close(q.n, [-1, 0, 0]), q.n);
});

t('横截面两边算出来的位置一样（接缝处没有裂口）', () => {
  const B = new Bend(strip());
  B.cuts.forEach((c) => [0, T].forEach((z) => {
    const k = B.seg(c);
    assert.ok(close(B.put(c, 7, z, k).p, B.put(c, 7, z, Math.max(0, k - 1)).p, 1e-9), `切分线 ${c}`);
  }));
});

t('弯好的板是封闭的：每条边都恰好被两个三角形用到；带孔也一样', () => {
  const B = new Bend(strip());
  const outer = rect(0, 0, 100, 30), hole = rect(45, 10, 70, 20).reverse();
  // 带孔的矩形切成三角形（孔把板分成上下左右四块）
  const tris = [rect(0, 0, 45, 30), rect(70, 0, 100, 30), rect(45, 0, 70, 10), rect(45, 20, 70, 30)].flatMap(fan);
  const g = bentSolid(B, [outer, hole], tris, T);
  assert.equal(g.position.length, g.normal.length);
  let vol = 0;
  for (let i = 0; i < g.position.length; i += 9) {
    const [a, b, c] = [0, 3, 6].map((k) => g.position.slice(i + k, i + k + 3));
    vol += (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6;
    const len = Math.hypot(...g.normal.slice(i, i + 3));
    assert.ok(Math.abs(len - 1) < 1e-6);
  }
  const want = (100 * 30 - 25 * 10) * T;
  assert.ok(Math.abs(vol - want) < 0.01 * want, `体积 ${vol} 应接近 ${want}（面都朝外）`);
  const edge = new Map();
  const key = (p) => p.map((v) => Math.round(v * 1e4)).join(',');
  const whole = bentSolid(B, [outer], fan(outer), T);        // 实心板：三角形的边两两相接
  for (let i = 0; i < whole.position.length; i += 9) {
    const P = [0, 3, 6].map((k) => key(whole.position.slice(i + k, i + k + 3)));
    [[0, 1], [1, 2], [2, 0]].forEach(([a, b]) => { const q = [P[a], P[b]].sort().join('|'); edge.set(q, (edge.get(q) || 0) + 1); });
  }
  assert.ok([...edge.values()].every((v) => v === 2), '有裂口');
});

t('竖着的板（轴向是 y）也能弯', () => {
  const B = new Bend(strip('y'));
  assert.ok(close(B.put(5, 10, 0).p, [10, 5, T], 1e-6), B.put(5, 10, 0).p);
  const q = B.put(0, 100, T / 2).p;
  assert.ok(Math.abs(q[2] - (T / 2 + R + 40)) < 1e-6, q);
});

t('切缝和雕刻跟着弯；轮廓线上下两圈', () => {
  const B = new Bend(strip());
  const l = bentLines(B, [[[50, 0], [50, 30]]], T + 0.05);
  assert.equal(l.length, 6);
  const top = B.put(50, 0, T + 0.05).p;
  assert.ok(close(l.slice(0, 3), top));
  assert.equal(bentLines(B, [[[30, 5], [70, 5]]], 0).length / 6, N + 2);          // 横穿软段的线分成一小截一小截
  const e = bentEdges(B, [rect(0, 0, 100, 30)], T);
  assert.equal(e.length / 6, 2 * (2 * (N + 2) + 2) + 4);                          // 上下两圈 + 4 条竖棱
  const f = bentFace(B, fan(rect(42, 5, 58, 25)), T + 0.05, false);
  assert.ok(f.position.length > 0 && f.position.length === f.normal.length);
});

t('照镜子翻面：翻两次等于没翻；位置 = 正反面对调', () => {
  const b = strip(), f = flipBend(b, T), g = flipBend(f, T);
  b.m.forEach((m, i) => assert.ok(close(m, g.m[i], 1e-9)));
  const p = new Bend(b).put(80, 4, 0.5).p, q = new Bend(f).put(80, 4, T - 0.5).p;
  assert.ok(close([p[0], p[1], T - p[2]], q, 1e-9), `${p} ${q}`);
  assert.equal(bentFrame(new Bend(b), 80, 4), b.m[b.m.length - 2]);
});

console.log(`PASS bend.test：${n} 项（硬段 / 软段位置、接缝无裂口、实体封闭且体积对、竖向、切缝和雕刻、翻面）`);
