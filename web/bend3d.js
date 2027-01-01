// 弯板（活铰链）弯好以后的 3D 形状。纯计算，不碰画面，node 里能测。
//
// 弯法由后端（assembly_bend.py）算好：
//   { axis: [x, y] 沿哪个方向弯（图纸坐标里的单位向量，垂直于切缝）,
//     s: [s0, s1, …] 一串横截面的位置（从小到大）, m: [[16 位列主序矩阵], …] 每个横截面相对整块板的位置 }
// 两个横截面之间线性过渡；两头位置一样的一段是硬的（平的）。

const EPS = 1e-9;

export class Bend {
  constructor(b) {
    this.a = b.axis;
    this.s = b.s;
    this.m = b.m;
    // 切分线：第一个和最后一个以外的横截面（板头伸出去的部分跟着头尾走）
    this.cuts = b.s.slice(1, -1).filter((v, i, l) => !i || v - l[i - 1] > 1e-6);
  }

  // 沿轴向的位置
  at(x, y) { return this.a[0] * x + this.a[1] * y; }

  seg(s) {
    let lo = 0, hi = this.s.length - 2;
    while (lo < hi) { const k = (lo + hi + 1) >> 1; if (this.s[k] <= s + EPS) lo = k; else hi = k - 1; }
    while (lo < this.s.length - 2 && this.s[lo + 1] - this.s[lo] < 1e-6) lo++;
    return lo;
  }

  // 图纸上的点 (x, y)、离图纸背面 z → 弯好以后的位置和那里的板面朝向。k：算在第几段里（交界处的点两边都能算）
  put(x, y, z, k) {
    const s = this.at(x, y);
    const i = k == null ? this.seg(s) : k;
    const s0 = this.s[i], d = this.s[i + 1] - s0;
    const A = this.m[i], B = this.m[i + 1];
    const u = d < 1e-6 ? 0 : (s - s0) / d;
    const p = [0, 0, 0], n = [0, 0, 0];
    for (let r = 0; r < 3; r++) {
      if (u <= 0 || u >= 1) {                                  // 正好在横截面上，或者在板头外面：跟着那个横截面走
        const M = u <= 0 ? A : B;
        p[r] = M[r] * x + M[4 + r] * y + M[8 + r] * z + M[12 + r];
        n[r] = M[8 + r];
        continue;
      }
      // 在两个横截面之间：把点分别移到两边的横截面上，再按远近平均
      const ax = x - this.a[0] * u * d, ay = y - this.a[1] * u * d;
      const bx = ax + this.a[0] * d, by = ay + this.a[1] * d;
      const a = A[r] * ax + A[4 + r] * ay + A[8 + r] * z + A[12 + r];
      const b = B[r] * bx + B[4 + r] * by + B[8 + r] * z + B[12 + r];
      p[r] = a + (b - a) * u;
      n[r] = A[8 + r] + (B[8 + r] - A[8 + r]) * u;
    }
    const L = Math.hypot(n[0], n[1], n[2]) || 1;
    return { p, n: [n[0] / L, n[1] / L, n[2] / L] };
  }

  // 一条折线在切分线处加点：[{ x, y, k }] 的小段 [[p, q, 段号]…]
  split(pts, closed) {
    const out = [];
    const n = pts.length;
    for (let i = 0; i < (closed ? n : n - 1); i++) {
      const p = pts[i], q = pts[(i + 1) % n];
      const a = this.at(p[0], p[1]), b = this.at(q[0], q[1]);
      const cut = this.cuts.filter((c) => (c - a) * (c - b) < 0 && Math.abs(c - a) > 1e-7 && Math.abs(c - b) > 1e-7)
        .map((c) => (c - a) / (b - a)).sort((x, y) => x - y);
      const ts = [0, ...cut, 1];
      for (let j = 0; j + 1 < ts.length; j++) {
        const at = (t) => [p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t];
        const u = at(ts[j]), v = at(ts[j + 1]);
        out.push([u, v, this.seg(this.at((u[0] + v[0]) / 2, (u[1] + v[1]) / 2)), i, j === 0]);
      }
    }
    return out;
  }

  // 一个三角形按切分线切开：[[多边形顶点…], 段号]
  tri(T) {
    const sv = T.map(([x, y]) => this.at(x, y));
    const lo = Math.min(...sv), hi = Math.max(...sv);
    const bounds = [-Infinity, ...this.cuts.filter((c) => c > lo + 1e-7 && c < hi - 1e-7), Infinity];
    const out = [];
    for (let i = 0; i + 1 < bounds.length; i++) {
      let P = T;
      if (bounds[i] > -Infinity) P = clip(P, (q) => this.at(q[0], q[1]) - bounds[i]);
      if (bounds[i + 1] < Infinity) P = clip(P, (q) => bounds[i + 1] - this.at(q[0], q[1]));
      if (P.length >= 3) {
        const c = P.reduce((m, q) => m + this.at(q[0], q[1]), 0) / P.length;
        out.push([P, this.seg(c)]);
      }
    }
    return out;
  }
}

// 凸多边形留下 f ≥ 0 的一半
function clip(P, f) {
  const out = [];
  for (let i = 0; i < P.length; i++) {
    const p = P[i], q = P[(i + 1) % P.length];
    const a = f(p), b = f(q);
    if (a >= 0) out.push(p);
    if ((a > 0 && b < 0) || (a < 0 && b > 0)) out.push([p[0] + (q[0] - p[0]) * a / (a - b), p[1] + (q[1] - p[1]) * a / (a - b)]);
  }
  return out;
}

// 平面图形（三角形列表）弯到离图纸背面 z 的那一层：{ position, normal }（每 9 个数一个三角形）。flip：朝向背面
export function bentFace(bend, tris, z, flip) {
  const position = [], normal = [];
  tris.forEach((T) => bend.tri(T).forEach(([P, k]) => {
    const v = P.map(([x, y]) => bend.put(x, y, z, k));
    for (let i = 1; i + 1 < v.length; i++) {
      const t = flip ? [v[0], v[i + 1], v[i]] : [v[0], v[i], v[i + 1]];
      t.forEach((q) => { position.push(...q.p); normal.push(...(flip ? q.n.map((c) => -c) : q.n)); });
    }
  }));
  return { position, normal };
}

// 弯好的板：上下两面 + 一圈侧面。rings：[外轮廓, 孔…]；tris：图形切成的三角形；t：板厚
export function bentSolid(bend, rings, tris, t) {
  const top = bentFace(bend, tris, t, false), bot = bentFace(bend, tris, 0, true);
  const position = top.position.concat(bot.position), normal = top.normal.concat(bot.normal);
  rings.forEach((ring, r) => {
    const ccw = area(ring) > 0;
    const s = (r === 0) === ccw ? 1 : -1;                       // 外轮廓逆时针 / 孔顺时针：走的方向右边是外面
    bend.split(ring, true).forEach(([p, q, k]) => {
      const a = bend.put(p[0], p[1], 0, k).p, b = bend.put(q[0], q[1], 0, k).p;
      const c = bend.put(q[0], q[1], t, k).p, d = bend.put(p[0], p[1], t, k).p;
      const n = cross(sub(b, a), sub(d, a)).map((v) => v * s);
      const L = Math.hypot(...n) || 1;
      const m = n.map((v) => v / L);
      (s > 0 ? [a, b, c, a, c, d] : [a, c, b, a, d, c]).forEach((v) => { position.push(...v); normal.push(...m); });
    });
  });
  return { position, normal };
}

// 轮廓线：上下两圈 + 拐角处的竖线（拐得大于 25°）。每 6 个数一条线
export function bentEdges(bend, rings, t) {
  const out = [];
  rings.forEach((ring) => {
    const n = ring.length;
    bend.split(ring, true).forEach(([p, q, k, i, first]) => {
      const a = bend.put(p[0], p[1], 0, k).p, b = bend.put(q[0], q[1], 0, k).p;
      const c = bend.put(p[0], p[1], t, k).p, d = bend.put(q[0], q[1], t, k).p;
      out.push(...a, ...b, ...c, ...d);
      if (first) {
        const o = ring[(i + n - 1) % n], e = ring[(i + 1) % n];
        const u = [p[0] - o[0], p[1] - o[1]], v = [e[0] - p[0], e[1] - p[1]];
        const w = Math.abs(Math.atan2(u[0] * v[1] - u[1] * v[0], u[0] * v[0] + u[1] * v[1]));
        if (w > 25 * Math.PI / 180) out.push(...a, ...c);
      }
    });
  });
  return out;
}

// 板面上的线（切缝、雕刻线）：在离图纸背面 z 的那一层。每 6 个数一条线
export function bentLines(bend, lines, z) {
  const out = [];
  lines.forEach((l) => bend.split(l, false).forEach(([p, q, k]) => out.push(...bend.put(p[0], p[1], z, k).p, ...bend.put(q[0], q[1], z, k).p)));
  return out;
}

// 整件东西照镜子翻过来（每块板翻个面装）以后的弯法：板的位置由 applyView 翻，弯法跟着把正反面对调
export function flipBend(b, t) {
  return { ...b, m: b.m.map((m) => [m[0], m[1], -m[2], 0, m[4], m[5], -m[6], 0, -m[8], -m[9], m[10], 0, m[8] * t + m[12], m[9] * t + m[13], t - m[10] * t - m[14], 1]) };
}

// 某一点处的局部坐标 → 整块板坐标（16 位列主序）：给贴在板边上的标记用
export function bentFrame(bend, x, y) { return bend.m[bend.seg(bend.at(x, y))]; }

const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
function area(r) { let s = 0; for (let i = 0; i < r.length; i++) { const p = r[i], q = r[(i + 1) % r.length]; s += p[0] * q[1] - q[0] * p[1]; } return s / 2; }
