// Пространственный индекс карточек «в пустоте»: корзины по сетке мира, чтобы отсечение и попадание
// не обходили все элементы; в LOD — скопления по крупной сетке вместо отдельных карточек.
import { CARD_W, CARD_H } from "./layout.js";

export const VOID_BUCKET = 512;
export const VOID_LOD_BUCKET = 2048;

const hit = (b, r) => b.x < r.x + r.w && b.x + b.w > r.x && b.y < r.y + r.h && b.y + b.h > r.y;
const cell = (v, size) => Math.floor(v / size);

// boxes — [{id, x, y, w=CARD_W, h=CARD_H, ...}]; карточка попадает в корзину своего левого верхнего угла,
// поэтому запрос расширяется на размер карточки влево и вверх.
export function buildVoidIndex(boxes, bucket = VOID_BUCKET, lodBucket = VOID_LOD_BUCKET) {
  const byId = new Map();
  const grid = new Map();
  boxes.forEach((b, i) => {
    b.order = i; // порядок отрисовки: позже — выше
    byId.set(b.id, b);
    const k = cell(b.x, bucket) + "," + cell(b.y, bucket);
    let arr = grid.get(k);
    if (!arr) grid.set(k, (arr = []));
    arr.push(b);
  });
  let clusters = null;

  function query(rect, out = []) {
    if (!boxes.length) return out;
    const x0 = cell(rect.x - CARD_W, bucket);
    const x1 = cell(rect.x + rect.w, bucket);
    const y0 = cell(rect.y - CARD_H, bucket);
    const y1 = cell(rect.y + rect.h, bucket);
    if ((x1 - x0 + 1) * (y1 - y0 + 1) > grid.size) {
      for (const b of boxes) if (hit(b, rect)) out.push(b); // область больше всего индекса
      return out;
    }
    for (let cx = x0; cx <= x1; cx++) {
      for (let cy = y0; cy <= y1; cy++) {
        const arr = grid.get(cx + "," + cy);
        if (arr) for (const b of arr) if (hit(b, rect)) out.push(b);
      }
    }
    return out;
  }

  return {
    size: boxes.length,
    byId,
    query,
    // Верхняя карточка в точке или null.
    at(p) {
      let top = null;
      for (const b of query({ x: p.x, y: p.y, w: 0.001, h: 0.001 })) {
        if (p.x >= b.x && p.x < b.x + b.w && p.y >= b.y && p.y < b.y + b.h && (!top || b.order > top.order)) top = b;
      }
      return top;
    },
    // Скопления по крупной сетке (ограничивающий прямоугольник и число), пересекающие rect.
    clusters(rect) {
      if (!clusters) {
        const m = new Map();
        for (const b of boxes) {
          const k = cell(b.x, lodBucket) + "_" + cell(b.y, lodBucket);
          const c = m.get(k);
          if (!c) m.set(k, { id: k, kind: "cluster", x: b.x, y: b.y, w: b.w, h: b.h, n: 1, children: [] });
          else {
            const r = Math.max(c.x + c.w, b.x + b.w);
            const btm = Math.max(c.y + c.h, b.y + b.h);
            c.x = Math.min(c.x, b.x);
            c.y = Math.min(c.y, b.y);
            c.w = r - c.x;
            c.h = btm - c.y;
            c.n++;
          }
        }
        clusters = [...m.values()];
      }
      return clusters.filter((c) => hit(c, rect));
    },
  };
}
