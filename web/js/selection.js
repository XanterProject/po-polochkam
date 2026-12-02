// Выделение файлов: модель (set/toggle/range), клики и рамка на полотне.

export function rectsIntersect(a, b) {
  return a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
}

export function createSelection() {
  let set = new Set();
  let anchor = null;
  const subs = new Set();
  const notify = () => {
    for (const fn of [...subs]) fn();
  };
  const replace = (arr) => {
    const next = new Set(arr);
    if (next.size === set.size && [...next].every((x) => set.has(x))) return;
    set = next;
    notify();
  };
  return {
    set: (ids) => replace(ids),
    toggle(id) {
      const next = new Set(set);
      if (!next.delete(id)) next.add(id);
      replace(next);
    },
    // Включительный диапазон между fromId и toId в порядке ids, в любом направлении.
    range(ids, fromId, toId) {
      const a = ids.indexOf(fromId);
      const b = ids.indexOf(toId);
      if (a < 0 || b < 0) return;
      replace(ids.slice(Math.min(a, b), Math.max(a, b) + 1));
    },
    clear: () => replace([]),
    has: (id) => set.has(id),
    ids: () => [...set],
    size: () => set.size,
    anchor: () => anchor,
    setAnchor: (id) => {
      anchor = id;
    },
    onChange(fn) {
      subs.add(fn);
      return () => subs.delete(fn);
    },
  };
}

// Клик по файлу. order — упорядоченные id списка (для Shift), null — полотно (Shift = обычный клик).
export function handleClick(sel, id, mods, order) {
  if (mods.ctrl) {
    sel.toggle(id);
    sel.setAnchor(id);
  } else if (mods.shift && order && sel.anchor() !== null && order.includes(sel.anchor())) {
    sel.range(order, sel.anchor(), id);
  } else {
    sel.set([id]);
    sel.setAnchor(id);
  }
}

export function bindEscape(sel, doc = document) {
  doc.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    const t = e.target;
    if (t && t.matches && t.matches("input, select, textarea")) {
      // в поле: сначала очистить ввод, потом снять фокус; выделение не трогаем
      if (t.value && t.type !== "select-one") {
        t.value = "";
        t.dispatchEvent(new Event("input", { bubbles: true }));
      } else t.blur();
      return;
    }
    sel.clear();
  });
}

// F2 — переименовать единственный выделенный элемент. Не срабатывает в полях ввода,
// при открытом окне, меню или слое поверх полотна (busy) и при выделении из нескольких элементов.
// Окна (свойства, справка, подтверждения) — .modal-backdrop; опрос — .quiz; применение — .apply-overlay.
export const OVERLAY_SELECTOR = ".modal-backdrop, .quiz, .apply-overlay, .ctx-menu, [aria-modal='true']";
const defaultBusy = () => !!document.querySelector(OVERLAY_SELECTOR);
export function bindF2(sel, onRename, doc = document, busy = defaultBusy) {
  doc.addEventListener("keydown", (e) => {
    if (e.key !== "F2" || sel.size() !== 1) return;
    const t = e.target;
    if (t && t.matches && t.matches("input, select, textarea, [contenteditable]")) return;
    if (busy()) return;
    e.preventDefault();
    onRename(sel.ids()[0]);
  });
}

// Shift+перетаскивание по пустому месту полотна. Ctrl — добавить к текущему выделению.
// Берутся только карточки, которые сейчас в DOM (видимые); в LOD карточек нет.
export function attachRubberBand({ el, canvas, camera, selection, doc = document }) {
  canvas.onBackgroundDrag = (e, start) => {
    if (e.button !== 0 || !e.shiftKey) return false;
    e.preventDefault();
    const base = e.ctrlKey || e.metaKey ? selection.ids() : [];
    const band = document.createElement("div");
    band.className = "rubber-band";
    el.appendChild(band);
    const box = el.getBoundingClientRect();
    const onMove = (ev) => {
      const cur = {
        x: Math.min(Math.max(ev.clientX - box.left, 0), box.width),
        y: Math.min(Math.max(ev.clientY - box.top, 0), box.height),
      };
      const x = Math.min(start.x, cur.x);
      const y = Math.min(start.y, cur.y);
      const w = Math.abs(cur.x - start.x);
      const h = Math.abs(cur.y - start.y);
      Object.assign(band.style, { left: x + "px", top: y + "px", width: w + "px", height: h + "px" });
      const a = camera.screenToWorld({ x, y });
      const b = camera.screenToWorld({ x: x + w, y: y + h });
      const wr = { x: a.x, y: a.y, w: b.x - a.x, h: b.y - a.y };
      const hit = [];
      for (const n of el.querySelectorAll(".card-file")) {
        const id = +n.dataset.id;
        const bx = canvas.boxOf(id, "file");
        if (bx && rectsIntersect(wr, bx)) hit.push(id);
      }
      selection.set([...base, ...hit]);
    };
    const end = () => {
      doc.removeEventListener("pointermove", onMove);
      doc.removeEventListener("pointerup", end);
      doc.removeEventListener("pointercancel", end);
      band.remove();
    };
    doc.addEventListener("pointermove", onMove);
    doc.addEventListener("pointerup", end);
    doc.addEventListener("pointercancel", end);
    return true;
  };
}
