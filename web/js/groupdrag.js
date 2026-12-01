// Жесты групп на полотне: перенос за шапку (в другую группу / на пустое место) и изменение размера.
import { MIN_GROUP_W, MIN_GROUP_H } from "./layout.js";
import { showToast } from "./toast.js";

const DRAG_THRESHOLD = 3;

// Новый размер при перетаскивании края: e — ширина, s — высота, se — обе; не меньше минимума.
export function resizedSize(edge, start, dx, dy) {
  const out = {};
  if (edge === "e" || edge === "se") out.w = Math.max(MIN_GROUP_W, Math.round(start.w + dx));
  if (edge === "s" || edge === "se") out.h = Math.max(MIN_GROUP_H, Math.round(start.h + dy));
  return out;
}

// Можно ли вложить группу dragId в targetId: не в себя, не в потомка, не в текущего родителя, корзина — никак.
export function canDropGroup(store, dragId, targetId) {
  const d = store.group(dragId);
  const t = store.group(targetId);
  if (!d || !t || d.id === t.id || d.kind === "trash" || t.kind === "trash") return false;
  if ((d.parent_id ?? null) === t.id) return false;
  for (let g = t, n = 0; g && n < 200; g = g.parent_id != null ? store.group(g.parent_id) : null, n++) {
    if (g.id === d.id) return false;
  }
  return true;
}

const toastRoot = () => document.getElementById("overlay-root") || document.body;

// ctx: { el, store, camera, conn, positions, sizes, originOf, rootOf, invalidateRoot, schedule,
//        groupAt(screenPt, excludeId), boxOf(id), toggleCollapse, expand(id) }
export function createGroupDrag(ctx) {
  const { el, store, camera, conn, positions, sizes } = ctx;
  let g = null;
  let hoverEl = null;

  function setHover(id) {
    const n = id !== null ? el.querySelector(`.group[data-id="${id}"]`) : null;
    if (n === hoverEl) return;
    if (hoverEl) hoverEl.classList.remove("drop-target");
    if (n) n.classList.add("drop-target");
    hoverEl = n;
  }
  function relayout(id) {
    ctx.invalidateRoot(ctx.rootOf(id));
    ctx.schedule();
  }
  function finish() {
    setHover(null);
    if (g && g.ghost) g.ghost.remove();
    g = null;
  }

  // Оптимистичное изменение группы в store; на ошибке — откат (если её не изменили снова) и тост.
  function updateGroup(id, fields) {
    const before = store.group(id);
    if (!before) return;
    const was = {};
    for (const k of Object.keys(fields)) was[k] = before[k] ?? null;
    store.applyPatch({ upsert: { groups: [{ ...before, ...fields }] } });
    conn.send("group.update", { id, ...fields }).catch((err) => {
      const cur = store.group(id);
      if (cur && Object.keys(fields).every((k) => (cur[k] ?? null) === fields[k])) {
        store.applyPatch({ upsert: { groups: [{ ...cur, ...was }] } });
      }
      showToast("Не удалось перенести группу: " + err.message, toastRoot());
    });
  }

  return {
    active: () => !!g,
    startMove(id, pt) {
      const grp = store.group(id);
      if (!grp) return false;
      const b = ctx.boxOf(id);
      const w0 = camera.screenToWorld(pt);
      g = {
        type: "move", id, top: grp.parent_id == null, start: pt, origin: { ...ctx.originOf(grp) },
        grab: b ? { x: w0.x - b.x, y: w0.y - b.y } : { x: 0, y: 0 }, moved: false, target: null, ghost: null,
      };
      return true;
    },
    startResize(id, edge, pt) {
      const b = ctx.boxOf(id);
      if (!b) return false;
      g = { type: "resize", id, edge, start: pt, size: { w: b.w, h: b.h }, moved: false };
      return true;
    },
    move(pt, client) {
      if (!g) return;
      const dx = pt.x - g.start.x;
      const dy = pt.y - g.start.y;
      if (!g.moved && Math.hypot(dx, dy) < DRAG_THRESHOLD) return;
      g.moved = true;
      const z = camera.get().zoom;
      if (g.type === "resize") {
        sizes.set(g.id, resizedSize(g.edge, g.size, dx / z, dy / z));
        relayout(g.id);
        return;
      }
      if (g.top) {
        positions.set(g.id, { x: g.origin.x + dx / z, y: g.origin.y + dy / z });
        relayout(g.id);
      } else {
        if (!g.ghost) {
          g.ghost = document.createElement("div");
          g.ghost.className = "drag-ghost";
          g.ghost.textContent = "Группа «" + ((store.group(g.id) || {}).name || "") + "»";
          toastRoot().appendChild(g.ghost);
        }
        g.ghost.style.transform = `translate(${client.x + 14}px, ${client.y + 14}px)`;
      }
      const over = ctx.groupAt(pt, g.id);
      g.over = over;
      g.target = over !== null && canDropGroup(store, g.id, over) ? over : null;
      setHover(g.target);
    },
    end(pt, cancelled) {
      if (!g) return;
      const gs = g;
      finish();
      if (gs.type === "resize") {
        const o = sizes.get(gs.id);
        if (!gs.moved || !o) return;
        if (cancelled) {
          sizes.delete(gs.id);
          relayout(gs.id);
          return;
        }
        o.done = true;
        const { w, h } = o;
        const payload = { id: gs.id };
        if (w !== undefined) payload.w = w;
        if (h !== undefined) payload.h = h;
        conn.send("group.update", payload).catch((err) => {
          if (sizes.get(gs.id) === o) sizes.delete(gs.id);
          relayout(gs.id);
          showToast("Не удалось изменить размер группы: " + err.message, toastRoot());
        });
        return;
      }
      if (!gs.moved) {
        if (!cancelled) ctx.toggleCollapse(gs.id);
        return;
      }
      const o = positions.get(gs.id);
      if (cancelled) {
        if (o) {
          positions.delete(gs.id);
          relayout(gs.id);
        }
        return;
      }
      if (gs.target !== null) {
        // в другую группу: оптимистично, позиционное переопределение больше не нужно
        if (o) positions.delete(gs.id);
        updateGroup(gs.id, { parent_id: gs.target });
        if (ctx.expand) ctx.expand(gs.target); // свёрнутая цель раскрывается

        return;
      }
      if (gs.top) {
        if (!o) return;
        o.done = true;
        const cur = store.group(gs.id);
        if (cur && cur.x === o.x && cur.y === o.y) positions.delete(gs.id);
        conn.send("group.update", { id: gs.id, x: o.x, y: o.y }).catch((err) => {
          console.warn(err.message);
          if (positions.get(gs.id) === o) positions.delete(gs.id);
          relayout(gs.id);
        });
        return;
      }
      if (gs.over !== null && gs.over !== undefined) return; // над группой, куда нельзя, — ничего
      const p = camera.screenToWorld(pt);
      updateGroup(gs.id, { parent_id: null, x: Math.round(p.x - gs.grab.x), y: Math.round(p.y - gs.grab.y) });
    },
  };
}
