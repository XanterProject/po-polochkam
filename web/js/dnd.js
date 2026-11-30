// Перетаскивание файлов (из панели и с полотна) на группы и на панель. Клик = выделение.
import { handleClick } from "./selection.js";
import { filesWord } from "./sidebar.js";
import { showToast } from "./toast.js";

const THRESHOLD = 4;
const FLIGHT_MS = 220;

const reducedMotion = () =>
  typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;
// Откат оптимистичного переноса: только файлы, всё ещё лежащие там, куда их положила эта операция;
// остальные поля берутся из текущего состояния, а не из устаревшего снимка.
export function rollbackFiles(prev, gid, getFile) {
  const out = [];
  for (const f of prev) {
    const cur = getFile(f.id);
    if (cur && (cur.group_id ?? null) === gid) out.push({ ...cur, group_id: f.group_id ?? null });
  }
  return out;
}

const inRect = (r, x, y) => x >= r.left && x < r.right && y >= r.top && y < r.bottom;

export function createDnd({ store, conn, selection, canvas, camera, canvasEl, listEl, sidebarEl, overlayRoot, listIds }) {
  let press = null;
  let drag = null;
  let hoverNode = null;

  function onDown(e, source) {
    if (e.button !== 0 || press) return;
    const el = e.target.closest && e.target.closest(source === "canvas" ? ".card-file, .card-link" : ".vl-row");
    if (!el || !el.dataset.id) return;
    press = {
      id: +el.dataset.id, source, el, link: el.classList.contains("card-link"), x: e.clientX, y: e.clientY,
      mods: { ctrl: e.ctrlKey || e.metaKey, shift: e.shiftKey },
    };
    document.addEventListener("pointermove", onMove);
    document.addEventListener("pointerup", onUp);
    document.addEventListener("pointercancel", cleanup);
    document.addEventListener("keydown", onKey, true);
  }
  canvasEl.addEventListener("pointerdown", (e) => onDown(e, "canvas"));
  listEl.addEventListener("pointerdown", (e) => onDown(e, "list"));

  function cleanup() {
    document.removeEventListener("pointermove", onMove);
    document.removeEventListener("pointerup", onUp);
    document.removeEventListener("pointercancel", cleanup);
    document.removeEventListener("keydown", onKey, true);
    setHover(null);
    if (drag) drag.ghost.remove();
    press = null;
    drag = null;
  }

  function startDrag() {
    if (press.link) {
      const ghost = document.createElement("div");
      ghost.className = "drag-ghost";
      overlayRoot.appendChild(ghost);
      const l = store.links().find((x) => x.id === press.id);
      const t = l && store.group(l.target_group_id);
      ghost.textContent = "Ярлык «" + (t ? t.name : "?") + "»";
      drag = { link: press.id, ids: [], ghost, from: press.el.getBoundingClientRect(), clone: press.el.cloneNode(true) };
      return;
    }
    // карточка вне выделения — перетаскивается (и выделяется) только она
    if (!selection.has(press.id)) {
      selection.set([press.id]);
      selection.setAnchor(press.id);
    }
    const ghost = document.createElement("div");
    ghost.className = "drag-ghost";
    overlayRoot.appendChild(ghost);
    // источник полёта фиксируем сейчас: строка списка может быть переиспользована при обновлении
    drag = {
      ids: selection.ids().filter((id) => store.file(id)), ghost,
      from: press.el.getBoundingClientRect(), clone: press.el.cloneNode(true),
    };
    ghost.textContent = filesWord(drag.ids.length);
  }

  function dropTarget(x, y) {
    if (inRect(sidebarEl.getBoundingClientRect(), x, y)) return { type: "sidebar" };
    const r = canvasEl.getBoundingClientRect();
    if (inRect(r, x, y)) {
      const gid = canvas.groupAt({ x: x - r.left, y: y - r.top });
      if (gid !== null) return { type: "group", id: gid };
    }
    return null;
  }

  function setHover(t) {
    const node = t && t.type === "group" ? canvasEl.querySelector(`.group[data-id="${t.id}"]`) : null;
    if (node !== hoverNode) {
      if (hoverNode) hoverNode.classList.remove("drop-target");
      if (node) node.classList.add("drop-target");
      hoverNode = node;
    }
    sidebarEl.classList.toggle("drop-target", !!t && t.type === "sidebar");
  }

  function onMove(e) {
    if (!drag) {
      if (Math.hypot(e.clientX - press.x, e.clientY - press.y) < THRESHOLD) return;
      startDrag();
    }
    drag.ghost.style.transform = `translate(${e.clientX + 14}px, ${e.clientY + 14}px)`;
    setHover(dropTarget(e.clientX, e.clientY));
  }

  function onUp(e) {
    const p = press;
    if (!drag) {
      cleanup();
      if (p.link) return;
      handleClick(selection, p.id, p.mods, p.source === "list" ? listIds() : null);
      return;
    }
    const target = dropTarget(e.clientX, e.clientY);
    const { ids, from, clone, link } = drag;
    cleanup();
    if (!target) return;
    if (link !== undefined) {
      if (target.type === "group") dropLink(link, target, from, clone);
    } else drop(ids, target, from, clone);
  }

  function onKey(e) {
    if (e.key !== "Escape") return;
    e.stopPropagation(); // отмена перетаскивания не сбрасывает выделение
    cleanup();
  }

  function targetPoint(target) {
    if (target.type === "sidebar") {
      const r = listEl.getBoundingClientRect();
      return { x: r.left + r.width / 2, y: r.top + 20 };
    }
    const r = canvasEl.getBoundingClientRect();
    const b = canvas.boxOf(target.id);
    if (!b) return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
    const s = camera.worldToScreen({ x: b.x + b.w / 2, y: b.y + 15 });
    return {
      x: Math.min(Math.max(r.left + s.x, r.left), r.right),
      y: Math.min(Math.max(r.top + s.y, r.top), r.bottom),
    };
  }

  // Клон карточки пролетает от источника к цели за 220 мс.
  function flight(clone, from, to) {
    if (reducedMotion() || typeof clone.animate !== "function") return;
    clone.classList.remove("selected");
    clone.classList.add("flight");
    Object.assign(clone.style, {
      position: "fixed", left: from.left + "px", top: from.top + "px", width: from.width + "px",
      height: from.height + "px", margin: "0", pointerEvents: "none", zIndex: "2000",
    });
    overlayRoot.appendChild(clone);
    const dx = to.x - (from.left + from.width / 2);
    const dy = to.y - (from.top + from.height / 2);
    const done = () => clone.remove();
    const a = clone.animate(
      [{ transform: "translate(0,0) scale(1)", opacity: 1 }, { transform: `translate(${dx}px,${dy}px) scale(.4)`, opacity: 0.2 }],
      { duration: FLIGHT_MS, easing: "cubic-bezier(.2,.8,.2,1)" });
    a.onfinish = done;
    setTimeout(done, FLIGHT_MS + 300);
  }

  // Оптимистично: сразу в store, на ошибке — откат и уведомление. type: files.assign | files.trash.
  function assignFiles(ids, gid, type = "files.assign") {
    const prev = ids.map((id) => store.file(id)).filter((f) => f && (f.group_id ?? null) !== gid);
    if (!prev.length) return false;
    store.applyPatch({ upsert: { files: prev.map((f) => ({ ...f, group_id: gid })) } });
    const file_ids = prev.map((f) => f.id);
    conn.send(type, type === "files.trash" ? { file_ids } : { file_ids, group_id: gid }).catch((err) => {
      const back = rollbackFiles(prev, gid, (id) => store.file(id));
      if (back.length) store.applyPatch({ upsert: { files: back } });
      showToast("Не удалось перенести файлы: " + err.message, overlayRoot);
    });
    return true;
  }

  function drop(ids, target, from, clone) {
    const gid = target.type === "group" ? target.id : null;
    const to = targetPoint(target);
    if (assignFiles(ids, gid)) flight(clone, from, to);
  }

  // Ярлык на группу: link.move, оптимистично, на ошибке — откат.
  function dropLink(id, target, from, clone) {
    const l = store.links().find((x) => x.id === id);
    if (!l || l.container_group_id === target.id) return;
    flight(clone, from, targetPoint(target));
    const was = l.container_group_id;
    store.applyPatch({ upsert: { links: [{ ...l, container_group_id: target.id }] } });
    conn.send("link.move", { id, container_group_id: target.id }).catch((err) => {
      const cur = store.links().find((x) => x.id === id);
      if (cur && cur.container_group_id === target.id) store.applyPatch({ upsert: { links: [{ ...cur, container_group_id: was }] } });
      showToast("Не удалось перенести ярлык: " + err.message, overlayRoot);
    });
  }

  return { cancel: cleanup, assignFiles };
}
