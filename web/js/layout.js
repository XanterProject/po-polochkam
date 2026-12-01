// Чистая раскладка групп в прямоугольники (мировые координаты).
export const CARD_W = 200;
export const CARD_H = 26;
export const GAP = 6;
export const HEADER_H = 34;
export const PAD = 10;
export const COLS = 3; // колонок у группы ширины по умолчанию
export const GROUP_W = COLS * CARD_W + (COLS - 1) * GAP + 2 * PAD;
export const MIN_GROUP_W = 220; // = CARD_W + 2*PAD: одна колонка влезает всегда
export const MIN_GROUP_H = 120;

// Сколько колонок карточек влезает в группу ширины w.
export const groupCols = (w) => Math.max(1, Math.floor((w - 2 * PAD + GAP) / (CARD_W + GAP)));

const defaultSize = (g) => g;

// Box {id, kind:"group"|"file"|"link", x, y, w, h, children:[Box], depth}
function grid(items, kind, x, y, cols, out) {
  items.forEach((it, i) => {
    const c = i % cols;
    const r = Math.floor(i / cols);
    out.push({ id: it.id, kind, x: x + c * (CARD_W + GAP), y: y + r * (CARD_H + GAP), w: CARD_W, h: CARD_H, children: [] });
  });
  return items.length ? Math.ceil(items.length / cols) * (CARD_H + GAP) : 0;
}

// Минимальная ширина группы: своя w и явные ширины подгрупп (рекурсивно) + отступы.
function minWidth(g, store, sizeOf, depth = 0) {
  let m = Math.max(MIN_GROUP_W, sizeOf(g).w ?? 0);
  if (store.isCollapsed(g.id) || depth > 100) return m;
  for (const sg of store.childGroups(g.id)) m = Math.max(m, minWidth(sg, store, sizeOf, depth + 1) + 2 * PAD);
  return m;
}

function place(g, store, x, y, w, depth, sizeOf) {
  const box = { id: g.id, kind: "group", x, y, w, h: HEADER_H, children: [], depth };
  if (store.isCollapsed(g.id) || depth > 100) return box;
  const inner = w - 2 * PAD;
  let cur = y + HEADER_H + PAD;
  for (const sg of store.childGroups(g.id)) {
    const sw = sizeOf(sg).w;
    const need = minWidth(sg, store, sizeOf, depth + 1);
    const sb = place(sg, store, x + PAD, cur, Math.max(sw ?? inner, need), depth + 1, sizeOf);
    box.children.push(sb);
    cur += sb.h + GAP;
  }
  const cols = groupCols(w);
  cur += grid(store.groupLinks(g.id), "link", x + PAD, cur, cols, box.children);
  cur += grid(store.groupFiles(g.id), "file", x + PAD, cur, cols, box.children);
  if (!box.children.length) cur += CARD_H + GAP; // пустое место под будущие файлы
  box.h = Math.max(cur - GAP + PAD - y, sizeOf(g).h ?? 0);
  return box;
}

// Раскладка группы верхнего уровня (или любой группы как корня) от её x,y.
// sizeOf(g) -> {w, h} (null — по умолчанию): оптимистичный размер при перетаскивании края.
export function layoutGroup(groupId, store, origin, sizeOf = defaultSize) {
  const g = store.group(groupId);
  if (!g) return null;
  const o = origin || g;
  const w = Math.max(sizeOf(g).w ?? GROUP_W, minWidth(g, store, sizeOf));
  return place(g, store, o.x, o.y, w, 0, sizeOf);
}

// Элементы «в пустоте»: без группы, но с x,y — карточки в своих координатах.
export function layoutVoid(store) {
  return store.voidItems().map((f) => ({ id: f.id, kind: "file", x: f.x, y: f.y, w: CARD_W, h: CARD_H, children: [], void: true }));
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
