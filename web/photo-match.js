// 照着实物图拼：给一张照片和几种都卡得上的拼法，挑出照片里的是哪一种，顺便认出照片是从哪个角度拍的。
//
// 纯算法，不用神经网络、不联网（前端和 node 测试共用，不碰页面）：
//   1. 抠图：用照片四周的颜色拟合一张平滑的背景，离背景远的像素就是东西；四周很花时退回「四周有哪几种颜色」
//   2. 粗找角度：每种拼法 × 6 种立法 × 正反（镜像）× 30 × 8 个方向，画出剪影，和照片的剪影比重合度
//   3. 精修角度：剪影重合 + 线条吻合（照片里的边缘 ↔ 画出来的板边，按方向分开比，正反两向都比）
//   4. 定夺：高分辨率下再加一条「同一块板的同一个面颜色应该差不多」；各种拼法互相借用对方的角度再比一遍，免得输在角度没找准
//
// 拼法之间差得不明显时分数也差不多，这时不能硬说是哪一种（看返回的 lead）。

const K = 6;                                   // 线条按方向分几档
const N0 = 48, N1 = 112, N2 = 168;             // 粗找 / 精修 / 定夺用的图有多大
const W1 = [1, 1.2, 0, 0];                     // 精修：剪影、画的线 → 照片、照片的线 → 画、颜色分块
const W2 = [1, 1, 2, 2.5];                      // 定夺（用仿真照片拟合出来的比例，见 scripts/assembly_lab/photo_exam.py）
const AZ = Array.from({ length: 30 }, (_, i) => i * 12);
const EL = [4, 11, 19, 27, 36, 46, 58, 74];
const UPS = [                                  // 6 种立法：哪根轴朝上（行 = 新的 x、y、z）
  [1, 0, 0, 0, 1, 0, 0, 0, 1], [1, 0, 0, 0, -1, 0, 0, 0, -1], [1, 0, 0, 0, 0, -1, 0, 1, 0],
  [1, 0, 0, 0, 0, 1, 0, -1, 0], [0, 0, 1, 0, 1, 0, -1, 0, 0], [0, 0, -1, 0, 1, 0, 1, 0, 0]];
const rad = (d) => d * Math.PI / 180;

// ------------------------------------------------------------------ 图像小工具（全部是 N × N 或 w × h 的一维数组）

function blur(src, w, h, s) {
  const r = Math.max(1, Math.ceil(3 * s));
  const k = new Float32Array(2 * r + 1);
  let sum = 0;
  for (let i = -r; i <= r; i++) sum += (k[i + r] = Math.exp(-i * i / (2 * s * s)));
  for (let i = 0; i < k.length; i++) k[i] /= sum;
  const a = new Float32Array(w * h), b = new Float32Array(w * h);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      let v = 0;
      for (let i = -r; i <= r; i++) { const q = x + i < 0 ? 0 : x + i >= w ? w - 1 : x + i; v += k[i + r] * src[y * w + q]; }
      a[y * w + x] = v;
    }
  }
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      let v = 0;
      for (let i = -r; i <= r; i++) { const q = y + i < 0 ? 0 : y + i >= h ? h - 1 : y + i; v += k[i + r] * a[q * w + x]; }
      b[y * w + x] = v;
    }
  }
  return b;
}

// 3×3 Sobel（边上重复）
function sobel(s, w, h) {
  const gx = new Float32Array(w * h), gy = new Float32Array(w * h);
  for (let y = 0; y < h; y++) {
    const u = (y ? y - 1 : 0) * w, c = y * w, d = (y < h - 1 ? y + 1 : y) * w;
    for (let x = 0; x < w; x++) {
      const l = x ? x - 1 : 0, r = x < w - 1 ? x + 1 : x;
      gx[c + x] = s[u + r] + 2 * s[c + r] + s[d + r] - s[u + l] - 2 * s[c + l] - s[d + l];
      gy[c + x] = s[d + l] + 2 * s[d + x] + s[d + r] - s[u + l] - 2 * s[u + x] - s[u + r];
    }
  }
  return [gx, gy];
}

// 离最近的「种子」多远（两遍扫的近似欧氏距离）。d 里种子是 0，其余是大数，原地改
function distance(d, n) {
  const a = 0.955, b = 1.3693;
  for (let y = 0; y < n; y++) {
    for (let x = 0; x < n; x++) {
      const i = y * n + x;
      let v = d[i];
      if (v === 0) continue;
      if (x && d[i - 1] + a < v) v = d[i - 1] + a;
      if (y) {
        if (d[i - n] + a < v) v = d[i - n] + a;
        if (x && d[i - n - 1] + b < v) v = d[i - n - 1] + b;
        if (x < n - 1 && d[i - n + 1] + b < v) v = d[i - n + 1] + b;
      }
      d[i] = v;
    }
  }
  for (let y = n - 1; y >= 0; y--) {
    for (let x = n - 1; x >= 0; x--) {
      const i = y * n + x;
      let v = d[i];
      if (v === 0) continue;
      if (x < n - 1 && d[i + 1] + a < v) v = d[i + 1] + a;
      if (y < n - 1) {
        if (d[i + n] + a < v) v = d[i + n] + a;
        if (x < n - 1 && d[i + n + 1] + b < v) v = d[i + n + 1] + b;
        if (x && d[i + n - 1] + b < v) v = d[i + n - 1] + b;
      }
      d[i] = v;
    }
  }
  return d;
}

function dilate(m, w, h, r) {
  const a = new Uint8Array(w * h), b = new Uint8Array(w * h);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) if (m[y * w + x]) for (let q = Math.max(0, x - r); q <= Math.min(w - 1, x + r); q++) a[y * w + q] = 1;
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) if (a[y * w + x]) for (let q = Math.max(0, y - r); q <= Math.min(h - 1, y + r); q++) b[q * w + x] = 1;
  return b;
}

function percentile(list, p) {
  if (!list.length) return 0;
  const s = Float32Array.from(list).sort();
  return s[Math.min(s.length - 1, Math.max(0, Math.round(p / 100 * (s.length - 1))))];
}

// RGBA → L、a、b 三张图（L 0~255，a / b 以 0 为中心）
function toLab(data, n) {
  const L = new Float32Array(n), A = new Float32Array(n), B = new Float32Array(n);
  const lin = Float64Array.from({ length: 256 }, (_, i) => { const c = i / 255; return c > 0.04045 ? ((c + 0.055) / 1.055) ** 2.4 : c / 12.92; });
  const f = (t) => (t > 0.008856 ? Math.cbrt(t) : 7.787 * t + 16 / 116);
  for (let i = 0; i < n; i++) {
    const r = lin[data[4 * i]], g = lin[data[4 * i + 1]], b = lin[data[4 * i + 2]];
    const x = f((0.412453 * r + 0.35758 * g + 0.180423 * b) / 0.950456), y = f(0.212671 * r + 0.71516 * g + 0.072169 * b), z = f((0.019334 * r + 0.119193 * g + 0.950227 * b) / 1.088754);
    L[i] = (116 * y - 16) * 2.55; A[i] = 500 * (x - y); B[i] = 200 * (y - z);
  }
  return [L, A, B];
}

// ------------------------------------------------------------------ 抠图

// 用四周的像素拟合二次曲面当背景（渐变、暗角都算在内）：返回每个像素离背景多远、四周 95% 的像素离多远、四周有多少像素合得上
function smoothBackground(ch, w, h, edge) {
  const n = w * h;
  const basis = (i) => { const x = (i % w) / w * 2 - 1, y = Math.floor(i / w) / h * 2 - 1; return [1, x, y, x * x, x * y, y * y]; };
  const E = [];
  for (let i = 0; i < n; i++) if (edge[i]) E.push(i);
  const B = E.map(basis);
  let keep = E.map(() => true);
  let C = null;
  for (let it = 0; it < 4; it++) {
    const M = Array.from({ length: 6 }, () => new Float64Array(9));
    E.forEach((i, k) => {
      if (!keep[k]) return;
      for (let a = 0; a < 6; a++) {
        for (let b = 0; b < 6; b++) M[a][b] += B[k][a] * B[k][b];
        for (let c = 0; c < 3; c++) M[a][6 + c] += B[k][a] * ch[c][i];
      }
    });
    for (let a = 0; a < 6; a++) M[a][a] += 1e-6;
    for (let a = 0; a < 6; a++) {                       // 高斯消元
      let p = a;
      for (let b = a + 1; b < 6; b++) if (Math.abs(M[b][a]) > Math.abs(M[p][a])) p = b;
      [M[a], M[p]] = [M[p], M[a]];
      for (let b = 0; b < 6; b++) if (b !== a) { const q = M[b][a] / M[a][a]; for (let c = a; c < 9; c++) M[b][c] -= q * M[a][c]; }
    }
    C = M.map((r, a) => [r[6] / r[a], r[7] / r[a], r[8] / r[a]]);
    const res = E.map((i, k) => [0, 1, 2].map((c) => Math.abs(ch[c][i] - B[k].reduce((s, v, a) => s + v * C[a][c], 0))));
    const sg = [0, 1, 2].map((c) => 1.48 * percentile(res.filter((_, k) => keep[k]).map((r) => r[c]), 50) + 0.4);
    keep = res.map((r) => r.every((v, c) => v < 3 * sg[c] + 2));
    if (keep.filter(Boolean).length < 0.3 * E.length) break;
  }
  const d = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    const b = basis(i);
    let s = 0;
    for (let c = 0; c < 3; c++) { let v = ch[c][i]; for (let a = 0; a < 6; a++) v -= b[a] * C[a][c]; s += v * v; }
    d[i] = Math.sqrt(s);
  }
  return { d, p95: percentile(E.filter((_, k) => keep[k]).map((i) => d[i]), 95), frac: keep.filter(Boolean).length / E.length };
}

// 去掉零星的点，只留最大的一块和不太小的几块
function clean(m, w, h) {
  const n = w * h;
  const e = new Uint8Array(n);
  for (let y = 1; y < h - 1; y++) for (let x = 1; x < w - 1; x++) {
    let all = 1;
    for (let b = -1; b <= 1 && all; b++) for (let a = -1; a <= 1; a++) if (!m[(y + b) * w + x + a]) { all = 0; break; }
    e[y * w + x] = all;
  }
  const o = dilate(e, w, h, 1);
  const lab = new Int32Array(n), size = [0], st = [];
  for (let i = 0; i < n; i++) {
    if (!o[i] || lab[i]) continue;
    const id = size.length;
    size.push(0); lab[i] = id; st.push(i);
    while (st.length) {
      const j = st.pop(), x = j % w, y = (j - x) / w;
      size[id]++;
      for (let b = Math.max(0, y - 1); b <= Math.min(h - 1, y + 1); b++) for (let a = Math.max(0, x - 1); a <= Math.min(w - 1, x + 1); a++) {
        const q = b * w + a;
        if (o[q] && !lab[q]) { lab[q] = id; st.push(q); }
      }
    }
  }
  const big = Math.max(...size);
  if (!big) return null;
  const out = new Uint8Array(n);
  let sum = 0;
  for (let i = 0; i < n; i++) if (lab[i] && size[lab[i]] > 0.04 * big) { out[i] = 1; sum++; }
  return { mask: out, part: sum / n };
}

// 照片里的东西：返回 {mask, part: 占画面多少, plain: 背景干不干净}；抠不出来返回 null
export function segment(data, w, h) {
  const n = w * h;
  const ch = toLab(data, n).map((c, i) => { const b = blur(c, w, h, 0.8), k = i ? 1.4 : 0.8; for (let j = 0; j < n; j++) b[j] *= k; return b; });
  const b = Math.max(3, Math.floor(0.04 * Math.min(w, h)));
  const edge = new Uint8Array(n);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) if (x < b || y < b || x >= w - b || y >= h - b) edge[y * w + x] = 1;
  const s = smoothBackground(ch, w, h, edge);
  if (s.p95 < 13 && s.frac > 0.6) {
    const th = Math.max(7, 1.7 * s.p95);
    const r = clean(s.d.map((v) => (v > th ? 1 : 0)), w, h);
    if (r && r.part > 0.01 && r.part < 0.9) return { ...r, plain: true };
  }
  // 四周很花（木纹桌面、布）：四周的颜色聚成 5 种，离哪种都远的才算东西
  const E = [];
  for (let i = 0; i < n; i += 1) if (edge[i]) E.push([ch[0][i], ch[1][i], ch[2][i]]);
  let cen = [0, 1, 2, 3, 4].map((k) => E[Math.floor((k + 0.5) * E.length / 5)].slice());
  for (let it = 0; it < 12; it++) {
    const sum = cen.map(() => [0, 0, 0, 0]);
    for (const p of E) {
      let best = 0, bd = Infinity;
      cen.forEach((c, k) => { const q = (p[0] - c[0]) ** 2 + (p[1] - c[1]) ** 2 + (p[2] - c[2]) ** 2; if (q < bd) { bd = q; best = k; } });
      for (let c = 0; c < 3; c++) sum[best][c] += p[c];
      sum[best][3]++;
    }
    cen = cen.map((c, k) => (sum[k][3] ? sum[k].slice(0, 3).map((v) => v / sum[k][3]) : c));
  }
  const d = new Float32Array(n);
  for (let i = 0; i < n; i++) d[i] = Math.sqrt(Math.min(...cen.map((c) => (ch[0][i] - c[0]) ** 2 + (ch[1][i] - c[1]) ** 2 + (ch[2][i] - c[2]) ** 2)));
  const hist = new Float64Array(64);                      // 大津法找分界
  for (let i = 0; i < n; i++) hist[Math.min(63, Math.floor(d[i]))]++;
  let all = 0, tot = 0, w0 = 0, s0 = 0, best = -1, th = 16;
  hist.forEach((v, k) => { all += v * k; tot += v; });
  hist.forEach((v, k) => { w0 += v; s0 += v * k; if (w0 && w0 < tot) { const q = w0 * (tot - w0) * (s0 / w0 - (all - s0) / (tot - w0)) ** 2; if (q > best) { best = q; th = k + 1; } } });
  const r = clean(d.map((v) => (v > Math.max(12, Math.min(28, th)) ? 1 : 0)), w, h);
  return r && r.part > 0.01 && r.part < 0.9 ? { ...r, plain: false } : null;
}

// ------------------------------------------------------------------ 照片：归一化的剪影、线条、颜色

function edgesOf(lab, near, N) {
  const J = [0, 1, 2].map(() => new Float32Array(N * N));
  for (const c of lab) {
    const [gx, gy] = sobel(c, N, N);
    for (let i = 0; i < N * N; i++) { J[0][i] += gx[i] * gx[i]; J[1][i] += gx[i] * gy[i]; J[2][i] += gy[i] * gy[i]; }
  }
  const mag = new Float32Array(N * N), an = new Float32Array(N * N);
  const inner = [];
  for (let i = 0; i < N * N; i++) {
    mag[i] = Math.sqrt(J[0][i] + J[2][i]);
    an[i] = (0.5 * Math.atan2(2 * J[1][i], J[0][i] - J[2][i]) + Math.PI) % Math.PI;       // 垂直于线条的方向
    if (near[i]) inner.push(mag[i]);
  }
  const th = Math.max(14 * 112 / N, percentile(inner, 82) * 0.5);
  const D = [[0, 1], [1, 1], [1, 0], [1, -1]];
  const pts = [], dir = [];
  for (let y = 0; y < N; y++) for (let x = 0; x < N; x++) {
    const i = y * N + x;
    if (!near[i] || mag[i] <= th) continue;
    const [dy, dx] = D[Math.round(an[i] / (Math.PI / 4)) % 4];
    const at = (b, a) => mag[((b + N) % N) * N + (a + N) % N];
    if (mag[i] < at(y - dy, x - dx) || mag[i] < at(y + dy, x + dx)) continue;
    pts.push(i); dir.push(Math.round(an[i] / (Math.PI / K)) % K);
  }
  return { pts: Int32Array.from(pts), dir: Uint8Array.from(dir) };
}

const FAR = 1000;
// 每个方向档一张距离图：同一档的线 0 起，差一档的多算 0.8
function dirMaps(pts, dir, N) {
  const near = [], out = [];
  for (let k = 0; k < K; k++) { const d = new Float32Array(N * N).fill(FAR); pts.forEach((i, j) => { if (dir[j] === k) d[i] = 0; }); near.push(distance(d, N)); }
  for (let k = 0; k < K; k++) {
    const a = near[k], b = near[(k + 1) % K], c = near[(k + K - 1) % K];
    const o = new Float32Array(N * N);
    for (let i = 0; i < N * N; i++) o[i] = Math.min(a[i], Math.min(b[i], c[i]) + 0.8, 8);
    out.push(o);
  }
  return out;
}

function level(lab, mask, w, h, box, N, edges) {
  const [x0, y0, x1, y1] = box;
  const k = (N - 8) / Math.max(x1 - x0, y1 - y0);
  const S = Math.max(1, Math.round(1 / k));                 // 缩小时每个格子取 S × S 个点平均
  const m = new Uint8Array(N * N), col = lab.map(() => new Float32Array(N * N));
  for (let v = 0; v < N; v++) for (let u = 0; u < N; u++) {
    let c = 0;
    const s = [0, 0, 0];
    for (let b = 0; b < S; b++) for (let a = 0; a < S; a++) {
      const x = ((u + (a + 0.5) / S) - N / 2) / k + (x0 + x1) / 2 - 0.5, y = ((v + (b + 0.5) / S) - N / 2) / k + (y0 + y1) / 2 - 0.5;
      const fx = Math.min(w - 1.001, Math.max(0, x)), fy = Math.min(h - 1.001, Math.max(0, y));
      const ix = Math.floor(fx), iy = Math.floor(fy), p = fx - ix, q = fy - iy, i = iy * w + ix;
      const g = (t) => (t[i] * (1 - p) + t[i + 1] * p) * (1 - q) + (t[i + w] * (1 - p) + t[i + w + 1] * p) * q;
      c += x > -1 && y > -1 && x < w && y < h ? g(mask) : 0;
      for (let j = 0; j < 3; j++) s[j] += g(lab[j]);
    }
    m[v * N + u] = c / (S * S) > 0.5 ? 1 : 0;
    for (let j = 0; j < 3; j++) col[j][v * N + u] = s[j] / (S * S);
  }
  if (!edges) return { N, mask: m };
  const g = col.map((c) => blur(c, N, N, 0.9 * N / 112));
  const e = edgesOf(g, dilate(m, N, N, 2), N);
  // 颜色差到多大就不再多罚（一两处反光不该说了算）：东西和它四周离平均色的第 90 百分位
  const near = dilate(m, N, N, 4), mean = [0, 0, 0], far = [];
  let n = 0;
  for (let i = 0; i < N * N; i++) if (near[i]) { n++; for (let c = 0; c < 3; c++) mean[c] += g[c][i]; }
  for (let i = 0; i < N * N; i++) if (near[i]) far.push((g[0][i] - mean[0] / n) ** 2 + (g[1][i] - mean[1] / n) ** 2 + (g[2][i] - mean[2] / n) ** 2);
  return { N, mask: m, lab: g, ...e, maps: dirMaps(e.pts, e.dir, N), cap: percentile(far, 90) + 1e-6 };
}

function flip(L) {                                         // 左右翻转的照片 = 东西的镜像
  const N = L.N;
  const f = (a) => { const o = new a.constructor(N * N); for (let y = 0; y < N; y++) for (let x = 0; x < N; x++) o[y * N + x] = a[y * N + N - 1 - x]; return o; };
  if (!L.lab) return { N, mask: f(L.mask) };
  const pts = L.pts.map((i) => i - i % N + N - 1 - i % N), dir = L.dir.map((d) => (K - d) % K);
  return { N, mask: f(L.mask), lab: L.lab.map(f), pts, dir, maps: dirMaps(pts, dir, N), cap: L.cap };
}

/** 读一张照片（RGBA）。返回 null = 抠不出东西。 */
export function readPhoto(data, w, h) {
  const s = segment(data, w, h);
  if (!s) return null;
  let x0 = w, y0 = h, x1 = 0, y1 = 0;
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) if (s.mask[y * w + x]) { x0 = Math.min(x0, x); x1 = Math.max(x1, x + 1); y0 = Math.min(y0, y); y1 = Math.max(y1, y + 1); }
  const box = [x0, y0, x1, y1];
  const lab = toLab(data, w * h);
  const lv = [level(lab, s.mask, w, h, box, N0, false), level(lab, s.mask, w, h, box, N1, true), level(lab, s.mask, w, h, box, N2, true)];
  return { w, h, box, mask: s.mask, plain: s.plain, aspect: (x1 - x0) / (y1 - y0), levels: [lv, lv.map(flip)] };
}

// ------------------------------------------------------------------ 拼好的东西：从某个角度看是什么样

function simplify(r, eps) {                                // 道格拉斯-普克（闭合）
  const n = r.length;
  if (n <= 8) return r;
  const keep = new Uint8Array(n);
  let far = 0, fd = -1;
  for (let i = 1; i < n; i++) { const d = Math.hypot(r[i][0] - r[0][0], r[i][1] - r[0][1]); if (d > fd) { fd = d; far = i; } }
  keep[0] = keep[far] = 1;
  const st = [[0, far], [far, n]];
  while (st.length) {
    const [a, b] = st.pop();
    const p = r[a], q = r[b % n], dx = q[0] - p[0], dy = q[1] - p[1], L = Math.hypot(dx, dy) || 1e-9;
    let m = -1, md = eps;
    for (let i = a + 1; i < b; i++) { const d = Math.abs(dx * (r[i][1] - p[1]) - dy * (r[i][0] - p[0])) / L; if (d > md) { md = d; m = i; } }
    if (m >= 0) { keep[m] = 1; st.push([a, m], [m, b]); }
  }
  return r.filter((_, i) => keep[i]);
}

// plates：{id: {outer, holes}}；pose：{id: 16 位列主序矩阵}
export class Shape {
  constructor(plates, pose, t) {
    const ids = Object.keys(pose);
    const world = (m, x, y, z) => [m[0] * x + m[4] * y + m[8] * z + m[12], m[1] * x + m[5] * y + m[9] * z + m[13], m[2] * x + m[6] * y + m[10] * z + m[14]];
    const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity], box = [];
    ids.forEach((id) => plates[id].outer.forEach(([x, y]) => [0, t].forEach((z) => { const p = world(pose[id], x, y, z); box.push(p); for (let a = 0; a < 3; a++) { lo[a] = Math.min(lo[a], p[a]); hi[a] = Math.max(hi[a], p[a]); } })));
    const cen = lo.map((v, a) => (v + hi[a]) / 2);
    const R = Math.max(...box.map((p) => Math.hypot(p[0] - cen[0], p[1] - cen[1], p[2] - cen[2]))) || 1;
    const V = [], sil = [], faces = [];
    const add = (ring) => { const a = V.length / 3; ring.forEach((p) => V.push((p[0] - cen[0]) / R, (p[1] - cen[1]) / R, (p[2] - cen[2]) / R)); return [a, V.length / 3]; };
    ids.forEach((id, n) => {
      const m = pose[id], pl = plates[id];
      const all = [pl.outer, ...(pl.holes || [])];
      const size = (r) => { const x = r.map((p) => p[0]), y = r.map((p) => p[1]); return Math.max(Math.max(...x) - Math.min(...x), Math.max(...y) - Math.min(...y)); };
      const coarse = all.map((r) => simplify(r, 0.006 * R)).filter((r, i) => r.length > 2 && (!i || size(r) > 0.02 * R));
      const fine = all.map((r) => simplify(r, 0.004 * R)).filter((r) => r.length > 2);
      const nz = [m[8], m[9], m[10]];
      [0, t].forEach((z) => {
        sil.push(coarse.map((r) => add(r.map(([x, y]) => world(m, x, y, z)))));
        faces.push({ id: n, rings: fine.map((r) => add(r.map(([x, y]) => world(m, x, y, z)))), n: z ? nz : nz.map((v) => -v) });
      });
      fine.forEach((r, h) => {
        let area = 0;
        r.forEach((p, i) => { const q = r[(i + 1) % r.length]; area += p[0] * q[1] - q[0] * p[1]; });
        const s = (area > 0) === (h === 0) ? 1 : -1;             // 外轮廓逆时针、孔顺时针时法线朝外
        r.forEach((p, i) => {
          const q = r[(i + 1) % r.length], dx = q[0] - p[0], dy = q[1] - p[1], L = Math.hypot(dx, dy) || 1e-9;
          const nx = s * dy / L, ny = -s * dx / L;
          faces.push({ id: n, rings: [add([world(m, p[0], p[1], 0), world(m, q[0], q[1], 0), world(m, q[0], q[1], t), world(m, p[0], p[1], t)])],
            n: [m[0] * nx + m[4] * ny, m[1] * nx + m[5] * ny, m[2] * nx + m[6] * ny] });
        });
      });
    });
    this.V = Float64Array.from(V);
    this.sil = sil;
    this.faces = faces;
    this.nSil = Math.max(...sil.flat().map((r) => r[1]), 0);
    this.P = new Float64Array(V.length / 3 * 2);
    this.cen = cen; this.R = R;
  }

  // 投影全部点，返回外接框
  project(M, fov) {
    const V = this.V, P = this.P, D = 1 / Math.sin(rad(fov / 2));
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (let i = 0, j = 0; i < V.length; i += 3, j += 2) {
      const a = V[i], b = V[i + 1], c = V[i + 2], z = M[6] * a + M[7] * b + M[8] * c + D;
      const x = (M[0] * a + M[1] * b + M[2] * c) / z, y = (M[3] * a + M[4] * b + M[5] * c) / z;
      P[j] = x; P[j + 1] = y;
      if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y;
    }
    return [x0, y0, x1, y1];
  }
}

// 相机（行 = 右、下、前）× 立法
function camera(p, up) {
  const a = rad(p[0]), e = rad(p[1]);
  const f = [-Math.cos(e) * Math.cos(a), -Math.cos(e) * Math.sin(a), -Math.sin(e)];
  let r = [f[1], -f[0], 0];
  const L = Math.hypot(r[0], r[1]) || 1e-9;
  r = [r[0] / L, r[1] / L, 0];
  let d = [f[1] * r[2] - f[2] * r[1], f[2] * r[0] - f[0] * r[2], f[0] * r[1] - f[1] * r[0]];
  if (p[2]) { const c = Math.cos(rad(p[2])), s = Math.sin(rad(p[2])); const q = r; r = r.map((v, i) => c * v + s * d[i]); d = d.map((v, i) => -s * q[i] + c * v); }
  const U = UPS[up], out = new Float64Array(9);
  [r, d, f].forEach((v, i) => { for (let j = 0; j < 3; j++) out[3 * i + j] = v[0] * U[j] + v[1] * U[3 + j] + v[2] * U[6 + j]; });
  return out;
}

// 填一个多边形（奇偶规则，可以有洞）：put(第几行, 从哪列, 到哪列)。格子中心在里面才算；
// 侧着看很薄的板（不到一格厚）一个中心都碰不到，改成把边线经过的格子都算上
let FX = new Float64Array(4096), FY = new Float64Array(4096);
const CUT = new Float64Array(1024);
function fill(P, rings, k, cx, cy, N, put) {
  let y0 = Infinity, y1 = -Infinity, area = 0, len = 0, n = 0;
  const h = N / 2;
  for (const [a, b] of rings) {
    if (n + 2 * (b - a) > FX.length) { const x = new Float64Array(2 * (n + 2 * (b - a))), y = new Float64Array(x.length); x.set(FX); y.set(FY); FX = x; FY = y; }
    let px = (P[2 * b - 2] - cx) * k + h, py = (P[2 * b - 1] - cy) * k + h;
    for (let i = a; i < b; i++) {
      const x = (P[2 * i] - cx) * k + h, y = (P[2 * i + 1] - cy) * k + h;
      FX[n] = px; FY[n] = py; FX[n + 1] = x; FY[n + 1] = y; n += 2;
      area += px * y - x * py; len += Math.abs(px - x) + Math.abs(py - y);
      if (y < y0) y0 = y; if (y > y1) y1 = y;
      px = x; py = y;
    }
  }
  const thin = Math.abs(area) < 0.7 * len;
  for (let y = Math.max(0, Math.floor(y0)), e = Math.min(N - 1, Math.floor(y1)); y <= e; y++) {
    const c = y + 0.5;
    let m = 0;
    for (let i = 0; i < n; i += 2) {
      const a = FY[i], b = FY[i + 1];
      if ((a <= c) !== (b <= c)) {
        let v = FX[i] + (c - a) / (b - a) * (FX[i + 1] - FX[i]), j = m++;       // 插入排序
        while (j > 0 && CUT[j - 1] > v) { CUT[j] = CUT[j - 1]; j--; }
        CUT[j] = v;
      }
      if (!thin) continue;
      const lo = Math.max(Math.min(a, b), y), hi = Math.min(Math.max(a, b), y + 1);
      if (lo > hi) continue;
      let u = FX[i], v = FX[i + 1];
      if (Math.abs(b - a) > 1e-9) { u = FX[i] + (lo - a) / (b - a) * (FX[i + 1] - FX[i]); v = FX[i] + (hi - a) / (b - a) * (FX[i + 1] - FX[i]); }
      put(y, Math.max(0, Math.floor(Math.min(u, v))), Math.min(N - 1, Math.floor(Math.max(u, v))));
    }
    for (let i = 0; i + 1 < m; i += 2) {
      const a = Math.max(0, Math.ceil(CUT[i] - 0.5)), b = Math.min(N - 1, Math.floor(CUT[i + 1] - 0.5));
      if (a <= b) put(y, a, b);
    }
  }
}

function silhouette(o, M, fov, N, out) {
  const [x0, y0, x1, y1] = o.project(M, fov);
  const k = (N - 8) / Math.max(x1 - x0, y1 - y0), cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
  out.fill(0);
  for (const rings of o.sil) fill(o.P, rings, k, cx, cy, N, (y, a, b) => out.fill(1, y * N + a, y * N + b + 1));
  return out;
}

function iou(a, b) {
  let i = 0, u = 0;
  for (let k = 0; k < a.length; k++) { i += a[k] & b[k]; u += a[k] | b[k]; }
  return u ? i / u : 0;
}

// 带遮挡的渲染：每个格子是哪块板的哪个面、离多远
function raster(o, M, fov, N) {
  const [x0, y0, x1, y1] = o.project(M, fov);
  const k = (N - 8) / Math.max(x1 - x0, y1 - y0), cx = (x0 + x1) / 2, cy = (y0 + y1) / 2, D = 1 / Math.sin(rad(fov / 2));
  const z = new Float32Array(N * N), id = new Int32Array(N * N).fill(-1), nx = new Float32Array(N * N), ny = new Float32Array(N * N), nz = new Float32Array(N * N);
  const V = o.V;
  for (const f of o.faces) {
    const n = [0, 1, 2].map((r) => M[3 * r] * f.n[0] + M[3 * r + 1] * f.n[1] + M[3 * r + 2] * f.n[2]);
    const a = 3 * f.rings[0][0];
    const p = [0, 1, 2].map((r) => M[3 * r] * V[a] + M[3 * r + 1] * V[a + 1] + M[3 * r + 2] * V[a + 2]);
    const dd = n[0] * p[0] + n[1] * p[1] + n[2] * (p[2] + D);
    if (dd >= -1e-9) continue;                            // 背对着相机
    const gx = n[0] / k / dd, gy = n[1] / k / dd, g0 = (n[0] * ((0.5 - N / 2) / k + cx) + n[1] * ((0.5 - N / 2) / k + cy) + n[2]) / dd;
    fill(o.P, f.rings, k, cx, cy, N, (y, u, v) => {
      for (let x = u, i = y * N + u; x <= v; x++, i++) {
        const q = g0 + gx * x + gy * y;                   // 1 / 深度
        if (q > z[i]) { z[i] = q; id[i] = f.id; nx[i] = n[0]; ny[i] = n[1]; nz[i] = n[2]; }
      }
    });
  }
  return { z, id, nx, ny, nz };
}

// 渲染图里看得见的线：板和板之间、面和面之间、前后错开的地方
function renderEdges(r, N) {
  const e = new Uint8Array(N * N);
  for (let y = 0; y < N - 1; y++) for (let x = 0; x < N - 1; x++) {
    const i = y * N + x;
    for (const j of [i + 1, i + N]) {
      const a = r.id[i], b = r.id[j];
      if (a < 0 && b < 0) continue;
      if (a < 0 || b < 0) { e[i] = 1; break; }
      const dz = Math.abs(r.z[i] - r.z[j]) / Math.max(r.z[i], r.z[j]), dn = Math.abs(r.nx[i] - r.nx[j]) + Math.abs(r.ny[i] - r.ny[j]) + Math.abs(r.nz[i] - r.nz[j]);
      if (a !== b ? dz > 0.008 || dn > 0.3 : dz > 0.02 || dn > 0.5) { e[i] = 1; break; }
    }
  }
  return e;
}

const EXP = Float32Array.from({ length: 801 }, (_, i) => Math.exp(-i / 100 / 1.5));    // 差 i/100 个格子算几分
const near1 = (d) => EXP[Math.min(800, Math.round(d * 100))];

// 一个角度下像不像：[剪影重合, 画的线在照片里有没有, 照片的线画里有没有, 颜色分块]。后两项慢，定夺时才算
function compare(o, M, fov, ph, final) {
  const N = ph.N;
  const r = raster(o, M, fov, N);
  const m = new Uint8Array(N * N);
  for (let i = 0; i < N * N; i++) m[i] = r.id[i] >= 0 ? 1 : 0;
  const I = iou(m, ph.mask);
  const e = renderEdges(r, N);
  const pts = [];
  for (let i = 0; i < N * N; i++) if (e[i]) pts.push(i);
  if (pts.length < 8 || !ph.pts.length) return [I, 0, 0, 0];
  const dir = edgeDirs(e, pts, N);
  let fwd = 0, back = 0;
  pts.forEach((i, k) => { fwd += near1(ph.maps[dir[k]][i]); });
  if (!final) return [I, fwd / pts.length, 0, 0];
  const maps = dirMaps(pts, dir, N);
  ph.pts.forEach((i, k) => { back += near1(maps[ph.dir[k]][i]); });
  return [I, fwd / pts.length, back / ph.pts.length, blocks(r, m, ph)];
}

// 画出来的线，每一点是什么方向：周围 5 × 5 格里明暗变化的主方向（只在线上算，比整张图平滑快得多）
const SPLAT = Array.from({ length: 49 }, (_, i) => Math.exp(-((i % 7 - 3) ** 2 + (Math.floor(i / 7) - 3) ** 2) / 2));
function edgeDirs(e, pts, N) {
  const P = N + 12, b = new Float32Array(P * P);              // 四周留 6 格，不用管越界
  for (const i of pts) {
    const o = (Math.floor(i / N) + 3) * P + i % N + 3;
    for (let v = 0, k = 0; v < 7; v++) for (let u = 0; u < 7; u++, k++) b[o + v * P + u] += SPLAT[k];
  }
  return pts.map((i) => {
    const o = (Math.floor(i / N) + 6) * P + i % N + 6;
    let a = 0, c = 0, d = 0;
    for (let v = -2; v <= 2; v++) for (let u = -2; u <= 2; u++) {
      const q = o + v * P + u, gx = b[q + 1] - b[q - 1], gy = b[q + P] - b[q - P];
      a += gx * gx; c += gx * gy; d += gy * gy;
    }
    return Math.round(((0.5 * Math.atan2(2 * c, a - d) + Math.PI) % Math.PI) / (Math.PI / K)) % K;
  });
}

// 同一块板的同一个面颜色应该差不多：按渲染的分块求平均色，看解释掉多少颜色变化（背景也算一块）
function blocks(r, m, ph) {
  const N = ph.N, n = N * N, [A, B, C] = ph.lab;
  const use = dilate(m.map((v, i) => v | ph.mask[i]), N, N, 4);
  const slot = new Map(), at = new Int32Array(n), sum = [];     // sum：每块 [L, a, b, 格子数]
  const q = (v) => Math.round(v * 1.3) + 1;
  const all = [0, 0, 0, 0];
  let last = NaN, k = 0;
  for (let i = 0; i < n; i++) {
    if (!use[i]) continue;
    const key = m[i] ? r.id[i] * 27 + q(r.nx[i]) * 9 + q(r.ny[i]) * 3 + q(r.nz[i]) : -1;
    if (key !== last) { last = key; k = slot.get(key); if (k === undefined) { slot.set(key, k = sum.length); sum.push(0, 0, 0, 0); } }
    at[i] = k;
    sum[k] += A[i]; sum[k + 1] += B[i]; sum[k + 2] += C[i]; sum[k + 3]++;
    all[0] += A[i]; all[1] += B[i]; all[2] += C[i]; all[3]++;
  }
  for (let j = 0; j < sum.length; j += 4) { sum[j] /= sum[j + 3]; sum[j + 1] /= sum[j + 3]; sum[j + 2] /= sum[j + 3]; }
  const a0 = all[0] / all[3], a1 = all[1] / all[3], a2 = all[2] / all[3], cap = ph.cap;
  let a = 0, b = 0;
  for (let i = 0; i < n; i++) {
    if (!use[i]) continue;
    const j = at[i];
    a += Math.min(cap, (A[i] - sum[j]) ** 2 + (B[i] - sum[j + 1]) ** 2 + (C[i] - sum[j + 2]) ** 2);
    b += Math.min(cap, (A[i] - a0) ** 2 + (B[i] - a1) ** 2 + (C[i] - a2) ** 2);
  }
  return 1 - a / (b || 1);
}

function climb(f, p, step, rounds) {                       // 逐个参数试探，越试越细
  let v = f(p);
  let st = step.slice();
  for (let r = 0; r < rounds; r++) {
    let better = false;
    for (let k = 0; k < p.length; k++) {
      for (const s of [1, -1]) {
        const q = p.slice();
        q[k] += s * st[k];
        if (q[1] < -8 || q[1] > 89 || q[3] < 10 || q[3] > 78) continue;
        const x = f(q);
        if (x > v + 1e-4) { p = q; v = x; better = true; break; }
      }
    }
    if (!better) st = st.map((x) => x / 2);
  }
  return [p, v];
}

const turn = (a, b) => { const d = Math.abs(a - b) % 360; return Math.min(d, 360 - d); };
const dot = (w, s) => w.reduce((a, v, i) => a + v * s[i], 0);

/**
 * 照片里是哪一种拼法。
 * @param photo readPhoto 的结果
 * @param plates {id: {outer, holes}}
 * @param cands [{pose: {id: 16 位列主序矩阵}, cost: 没接上的卡榫的代价}]，好的在前
 * @param t 板厚
 * @param opts {prior: 卡榫代价差 1 扣几分, tick: 每做一段调用一次（可以是异步的，让界面喘口气）}
 * @returns {order: 像的排前面 [{k: 第几个拼法, score, detail, up, mirror, view: [方位, 仰角, 滚转, 视场角]}], lead: 第一比第二多几分, fit: 剪影重合}
 */
export async function matchPhoto(photo, plates, cands, t, opts = {}) {
  const prior = opts.prior ?? 0.15, tick = opts.tick || (async () => {});
  const S = cands.map((c) => new Shape(plates, c.pose, t));
  const buf0 = new Uint8Array(N0 * N0), buf1 = new Uint8Array(N1 * N1);
  const views = [];
  for (let n = 0; n < S.length; n++) {
    const o = S[n], L = [];
    for (let u = 0; u < 6; u++) {
      for (const el of EL) for (const az of AZ) {
        const M = camera([az, el, 0], u);
        const b = o.project(M, 34);
        if (Math.abs(Math.log((b[2] - b[0]) / (b[3] - b[1]) / photo.aspect)) > 0.3) continue;       // 宽高比差太多
        silhouette(o, M, 34, N0, buf0);
        for (const f of [0, 1]) L.push([iou(buf0, photo.levels[f][0].mask), u, az, el, f]);
      }
      await tick(n, S.length, '找角度');
    }
    L.sort((a, b) => b[0] - a[0]);
    const seeds = [];
    for (const q of L) {
      if (seeds.every((s) => s[1] !== q[1] || s[4] !== q[4] || turn(s[2], q[2]) + Math.abs(s[3] - q[3]) > 20)) seeds.push(q);
      if (seeds.length >= 24) break;
    }
    // 剪影差不多的角度常有好几个（正着放和倒着放的方盒子剪影一样）：先在小图上各自挪到最好，再在大图上挪，最后按全部四项留 3 个
    const hit = (u, mask, N, buf) => (q) => iou(silhouette(o, camera(q, u), q[3], N, buf), mask);
    const near = seeds.map(([, u, az, el, f]) => {
      const [p, v] = climb(hit(u, photo.levels[f][0].mask, N0, buf0), [az, el, 0, 34], [6, 5, 3, 9], 4);
      return { v, u, f, p };
    }).sort((a, b) => b.v - a.v);
    const some = near.filter((a, i) => !near.slice(0, i).some((b) => a.u === b.u && a.f === b.f && turn(a.p[0], b.p[0]) + Math.abs(a.p[1] - b.p[1]) < 6)).slice(0, 10);
    const good = some.map(({ u, f, p }) => {
      const [q] = climb(hit(u, photo.levels[f][1].mask, N1, buf1), p, [4, 4, 2, 6], 4);
      return { v: dot(W2, compare(o, camera(q, u), q[3], photo.levels[f][1], true)), u, f, p: q };
    }).sort((a, b) => b.v - a.v).slice(0, 3);
    await tick(n, S.length, '对轮廓');
    const fine = [];
    for (const g of good) {
      const ph = photo.levels[g.f][1];
      const [p, v] = climb((q) => dot(W1, compare(o, camera(q, g.u), q[3], ph, false)), g.p, [3, 3, 1.5, 5], 4);
      fine.push({ v, u: g.u, f: g.f, p });
      await tick(n, S.length, '对线条');
    }
    views.push(fine.sort((a, b) => b.v - a.v));
  }
  const top = Math.max(...views.map((v) => (v[0] ? v[0].v : -1)));
  const pool = views.flatMap((v, n) => v.slice(0, 2).map((b) => ({ ...b, n }))).sort((a, b) => b.v - a.v);
  const out = [];
  for (let n = 0; n < S.length; n++) {
    const own = views[n][0];
    if (!own || own.v < top - 0.3) {                        // 明显不像，不用再细比
      out.push({ k: n, score: (own ? own.v : 0) - 1, detail: own ? compare(S[n], camera(own.p, own.u), own.p[3], photo.levels[own.f][2], true) : [0, 0, 0, 0], up: own ? own.u : 0, mirror: own ? own.f : 0, view: own ? own.p : [0, 20, 0, 34] });
      continue;
    }
    let best = { score: -Infinity, detail: [0, 0, 0, 0], up: 0, mirror: 0, view: null };
    const tries = [...views[n], ...pool.filter((q) => q.n !== n).slice(0, 4)]
      .map((b) => ({ ...b, w: dot(W2, compare(S[n], camera(b.p, b.u), b.p[3], photo.levels[b.f][2], true)) })).sort((a, b) => b.w - a.w).slice(0, 3);
    for (const b of tries) {
      const ph = photo.levels[b.f][2];
      const [p, v] = climb((q) => dot(W2, compare(S[n], camera(q, b.u), q[3], ph, true)), b.p, [1, 1, 0.7, 2], 2);
      const score = v - prior * ((cands[n].cost || 0) - (cands[0].cost || 0));
      if (score > best.score) best = { score, detail: compare(S[n], camera(p, b.u), p[3], ph, true), up: b.u, mirror: b.f, view: p };
      await tick(n, S.length, '比一比');
    }
    out.push({ k: n, ...best });
  }
  out.sort((a, b) => b.score - a.score);
  return { order: out, lead: out.length > 1 ? out[0].score - out[1].score : Infinity, fit: out[0].detail[0] };
}

/** 从某个角度画一张图（每个格子是哪块板、哪个面），考试程序用它造仿真照片。东西占满 size × size 的画面（四周留 4 格）。 */
export function renderView(plates, pose, t, view, size) {
  return raster(new Shape(plates, pose, t), camera(view, 0), view[3], size);
}

/** 拍照的角度：[方位, 仰角, 滚转, 视场角]，配合 applyView 转好的东西用。 */
export function photoCamera(best) {
  const [az, el, roll, fov] = best.view;
  return best.mirror ? [180 - az, el, -roll, fov] : [az, el, roll, fov];
}

/** 照片里的立法和正反套到一种拼法上：返回转正（需要时镜像）以后的矩阵表。镜像 = 每块板都翻个面装，卡榫照样对得上。 */
export function applyView(pose, up, mirror, t) {
  const U = UPS[up];
  const out = {};
  Object.entries(pose).forEach(([id, m]) => {
    const c = [0, 4, 8, 12].map((k) => [0, 1, 2].map((r) => U[3 * r] * m[k] + U[3 * r + 1] * m[k + 1] + U[3 * r + 2] * m[k + 2]));
    if (mirror) {                                          // 世界左右镜像 + 板自己上下面对调，合起来还是刚体
      c.forEach((v) => { v[0] = -v[0]; });
      c[3] = c[3].map((v, r) => v + t * c[2][r]);
      c[2] = c[2].map((v) => -v);
    }
    out[id] = [...c[0], 0, ...c[1], 0, ...c[2], 0, ...c[3], 1];
  });
  return out;
}
