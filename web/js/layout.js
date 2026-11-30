// Чистая раскладка групп в прямоугольники (мировые координаты).
export const CARD_W = 200;
export const CARD_H = 26;
export const GAP = 6;
export const HEADER_H = 34;
export const PAD = 10;
export const COLS = 3;
export const GROUP_W = COLS * CARD_W + (COLS - 1) * GAP + 2 * PAD;

// Box {id, kind:"group"|"file"|"link", x, y, w, h, children:[Box], depth}
function grid(items, kind, x, y, w, out) {
  const cw = (w - (COLS - 1) * GAP) / COLS;
  items.forEach((it, i) => {
    const c = i % COLS;
    const r = Math.floor(i / COLS);
    out.push({ id: it.id, kind, x: x + c * (cw + GAP), y: y + r * (CARD_H + GAP), w: cw, h: CARD_H, children: [] });
  });
  return items.length ? Math.ceil(items.length / COLS) * (CARD_H + GAP) : 0;
}

function place(g, store, x, y, w, depth) {
  const box = { id: g.id, kind: "group", x, y, w, h: HEADER_H, children: [], depth };
  if (store.isCollapsed(g.id)) return box;
  const inner = w - 2 * PAD;
  let cur = y + HEADER_H + PAD;
  for (const sg of store.childGroups(g.id)) {
    const sb = place(sg, store, x + PAD, cur, inner, depth + 1);
    box.children.push(sb);
    cur += sb.h + GAP;
  }
  cur += grid(store.groupLinks(g.id), "link", x + PAD, cur, inner, box.children);
  cur += grid(store.groupFiles(g.id), "file", x + PAD, cur, inner, box.children);
  if (!box.children.length) cur += CARD_H + GAP; // пустое место под будущие файлы
  box.h = cur - GAP + PAD - y;
  return box;
}

// Раскладка группы верхнего уровня (или любой группы как корня) от её x,y.
export function layoutGroup(groupId, store, origin) {
  const g = store.group(groupId);
  if (!g) return null;
  const o = origin || g;
  return place(g, store, o.x, o.y, GROUP_W, 0);
}

const hit = (b, r) => b.x < r.x + r.w && b.x + b.w > r.x && b.y < r.y + r.h && b.y + b.h > r.y;

// Только прямоугольники, пересекающие область; дети групп вне области не обходятся.
// maxDepth=0 — только корни (LOD), их дети не обходятся вовсе.
export function visibleBoxes(rootBoxes, rect, maxDepth = Infinity, out = []) {
  for (const b of rootBoxes) {
    if (!b || !hit(b, rect)) continue;
    out.push(b);
    if (maxDepth > 0 && b.children.length) visibleBoxes(b.children, rect, maxDepth - 1, out);
  }
  return out;
}
