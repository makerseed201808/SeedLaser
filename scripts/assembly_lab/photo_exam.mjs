// 「照着实物图拼」的考试：给每道题画一张仿真照片（随机角度、木色、光照、背景、暗角、木纹、噪点），看能不能挑出照片里的是哪种拼法。
// 题目由 photo_problems.py 出。用法：node scripts/assembly_lab/photo_exam.mjs 题目.json [只做前几题]
//
// 照片是同一套渲染画出来的，再加上光照和噪点；真照片更乱（杂物、反光、木纹桌面），成绩不能直接套用。
import fs from 'node:fs';
import { matchPhoto, readPhoto, renderView } from '../../web/photo-match.js';

const W = 420, H = 340;

function random(seed) {                                    // mulberry32：同一道题每次画出来的照片一样
  let a = seed >>> 0;
  return () => { a = (a + 0x6D2B79F5) >>> 0; let t = a; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}

export function fakePhoto(q, seed) {
  const r = random(seed * 7919 + 13), between = (a, b) => a + (b - a) * r();
  const view = [between(0, 360), between(14, 52), between(-3, 3), between(24, 50)];
  const S = 2, N = 300 * S;                                // 画大一倍再缩小，边缘才自然
  const v = renderView(q.plates, q.cands[q.real].pose, q.t, view, N);
  const pick = (l) => l[Math.floor(r() * l.length)];
  const wood = pick([[215, 190, 150], [190, 160, 120], [160, 130, 90], [225, 205, 170], [120, 90, 60]]).map((c) => c * between(0.85, 1.1));
  const back = pick([[235, 235, 235], [225, 215, 200], [65, 60, 60], [175, 150, 120], [170, 190, 180]]).map((c) => c * between(0.8, 1.05));
  const L = [between(-0.6, 0.6), -between(0.4, 0.9), -between(0.4, 0.9)], ll = Math.hypot(...L);
  const fx = between(0.01, 0.05), fy = between(0.05, 0.3), dark = between(0.35, 0.75), noise = between(2, 7);
  const big = new Float32Array(W * S * H * S * 3);
  const ox = (W * S - N) / 2, oy = (H * S - N) / 2;
  for (let y = 0; y < H * S; y++) for (let x = 0; x < W * S; x++) {
    const o = 3 * (y * W * S + x), u = x - ox, w = y - oy, i = w * N + u;
    const vig = 1 - 0.25 * ((x / (W * S) - 0.5) ** 2 + (y / (H * S) - 0.5) ** 2);
    let c = back.map((b) => b * vig);
    if (u >= 0 && w >= 0 && u < N - 1 && w < N - 1) {
      if (v.id[i] >= 0) {
        const sh = 0.42 + 0.58 * Math.max(0, (v.nx[i] * L[0] + v.ny[i] * L[1] + v.nz[i] * L[2]) / ll);
        const grain = 1 + 0.05 * Math.sin(x * fx + y * fy + 3 * Math.sin(x / 90));
        c = wood.map((b) => b * sh * grain * (1 + 0.04 * ((v.id[i] * 37) % 5 - 2)));
      }
      const edge = [i + 1, i + N].some((j) => (v.id[i] >= 0 || v.id[j] >= 0) && (v.id[i] !== v.id[j] || Math.abs(v.nx[i] - v.nx[j]) + Math.abs(v.ny[i] - v.ny[j]) + Math.abs(v.nz[i] - v.nz[j]) > 0.3));
      if (edge) c = c.map((b) => b * dark);                // 激光切出来的边发黑
    }
    for (let k = 0; k < 3; k++) big[o + k] = c[k];
  }
  const data = new Uint8ClampedArray(W * H * 4);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    const gauss = Math.sqrt(-2 * Math.log(1 - r())) * Math.cos(2 * Math.PI * r()) * noise;
    for (let k = 0; k < 3; k++) {
      let s = 0;
      for (let b = 0; b < S; b++) for (let a = 0; a < S; a++) s += big[3 * ((y * S + b) * W * S + x * S + a) + k];
      data[4 * (y * W + x) + k] = s / (S * S) + gauss;
    }
    data[4 * (y * W + x) + 3] = 255;
  }
  return { data, w: W, h: H, view };
}

if (process.argv[1] && import.meta.url.endsWith(process.argv[1].split('/').pop())) {
  const Q = JSON.parse(fs.readFileSync(process.argv[2])).slice(0, Number(process.argv[3] || 1e9));
  const R = [];
  for (const q of Q) {
    const img = fakePhoto(q, q.seed), t0 = Date.now();
    const photo = readPhoto(img.data, img.w, img.h);
    if (!photo) { R.push({ seed: q.seed, lost: true }); continue; }
    const r = await matchPhoto(photo, q.plates, q.cands, q.t);
    R.push({ seed: q.seed, ok: r.order[0].k === q.real, first: q.real === 0, lead: r.lead, fit: r.fit, n: q.cands.length, ms: Date.now() - t0 });
  }
  const S = R.filter((r) => !r.lost), pc = (l, f) => `${(100 * l.filter(f).length / Math.max(1, l.length)).toFixed(0)}%`;
  console.log(`${Q.length} 题（卡榫都分不出来的），抠不出来 ${R.length - S.length}；平均每题 ${(S.reduce((a, r) => a + r.n, 0) / S.length).toFixed(1)} 种拼法、${(S.reduce((a, r) => a + r.ms, 0) / S.length / 1000).toFixed(1)} 秒`);
  console.log(`挑对 ${pc(S, (r) => r.ok)}；不看照片直接用第一种 ${pc(S, (r) => r.first)}`);
  for (const [a, b] of [[0.1, Infinity], [0.05, 0.1], [0.02, 0.05], [0, 0.02]]) {
    const q = S.filter((r) => r.lead >= a && r.lead < b);
    console.log(`  领先第二名 ${a} 以上${b < 1e9 ? `、${b} 以下` : ''}：${q.length} 题，挑对 ${pc(q, (r) => r.ok)}${q.filter((r) => !r.ok).length && a >= 0.05 ? '，错的 ' + q.filter((r) => !r.ok).map((r) => r.seed).join('、') : ''}`);
  }
}
