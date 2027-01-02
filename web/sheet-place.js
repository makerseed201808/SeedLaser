// 给新放进二维画板的板找空位：避开画板上已有的东西。纯计算，不碰画面，node 里能测。
// 外框都是 [x0, y0, x1, y1]（mm，y 向上）。

// 一张草图（或几个图形）的外框：按路径的点和控制点算（曲线的真实外框只会更小）。没有图形时返回 null
export function itemsBox(items) {
  let b = null;
  (items || []).forEach((it) => (it.paths || []).forEach((p) => (p.segs || []).forEach((g) => {
    [[g[0], g[1]], [g[0] + (g[2] || 0), g[1] + (g[3] || 0)], [g[0] + (g[4] || 0), g[1] + (g[5] || 0)]].forEach(([x, y]) => {
      if (!b) b = [x, y, x, y];
      else { b[0] = Math.min(b[0], x); b[1] = Math.min(b[1], y); b[2] = Math.max(b[2], x); b[3] = Math.max(b[3], y); }
    });
  })));
  return b;
}

// taken：已经占着的外框；sizes：新板的 [宽, 高]，按顺序放。返回每块板外框左下角的 [x, y]。
// 从材料左上角开始一行一行往右排，撞上已有的东西就挪到它右边，这一行放不下就换行；离已有的东西、板和板之间都留 gap。
// 画板是空的时候，结果就是普通的一行一行排。材料放不下时接着往下排（和以前一样，「自动排版」可以重新排）。
export function placeOnSheet(sheet, taken, sizes, gap = 10) {
  let cx = gap; let cy = sheet.h - gap; let rowH = 0;
  let blocked = [];                                   // 这一行撞上过的
  const out = [];
  const newRow = () => {
    // 这一行放过板：从最高的那块下面开始；一块都没放下：降到撞上的东西里最高的那条底边下面。两种都一定会往下走
    cy = rowH > 0 || !blocked.length ? cy - rowH - gap : Math.max(...blocked.map((b) => b[1])) - gap;
    cx = gap; rowH = 0; blocked = [];
  };
  sizes.forEach(([w, h]) => {
    for (;;) {
      if (cx > gap && cx + w > sheet.w - gap) { newRow(); continue; }
      const hit = taken.filter((b) => b[0] < cx + w + gap - 1e-6 && b[2] > cx - gap + 1e-6 && b[1] < cy + gap - 1e-6 && b[3] > cy - h - gap + 1e-6);
      if (!hit.length) break;
      blocked.push(...hit);
      cx = Math.max(...hit.map((b) => b[2])) + gap;
    }
    out.push([cx, cy - h]);
    cx += w + gap;
    rowH = Math.max(rowH, h);
  });
  return out;
}
