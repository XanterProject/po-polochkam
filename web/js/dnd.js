// Перетаскивание файлов (из панели и с полотна) на группы и на панель. Клик = выделение.
import { handleClick } from "./selection.js";
import { filesWord, itemsWord } from "./sidebar.js";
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

export function createDnd({ store, conn, selection, canvas, camera, canvasEl, listEl, sidebarEl, tagsEl, overlayRoot, listIds }) {
  let press = null;
  let drag = null;
  let hoverNode = null;

  function onDown(e, source) {
    if (e.button !== 0 || press) return;
    if (e.target.closest && e.target.closest(".tag-x, .row-arrow")) return; // стрелка дерева — не выделение и не перенос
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
    ghost.textContent = (drag.ids.some((id) => store.file(id).kind === "dir") ? itemsWord : filesWord)(drag.ids.length);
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

  // ---------- перетаскивание тега из строки тегов ----------
  let tpress = null;
  let tdrag = null;
  let tHover = null;

  // Цель тега: файл (карточка на полотне или строка панели) либо группа; корзина не принимает теги.
  function tagTarget(x, y) {
    const sb = sidebarEl.getBoundingClientRect();
    if (inRect(sb, x, y)) {
      const row = document.elementFromPoint(x, y);
      const r = row && row.closest ? row.closest(".vl-row") : null;
      return r && r.dataset.id ? { type: "file", id: +r.dataset.id, el: r } : null;
    }
    const r = canvasEl.getBoundingClientRect();
    if (!inRect(r, x, y)) return null;
    const pt = { x: x - r.left, y: y - r.top };
    const fid = canvas.fileAt(pt);
    if (fid !== null) return { type: "file", id: fid, el: canvasEl.querySelector(`.card-file[data-id="${fid}"]`) };
    const gid = canvas.groupAt(pt);
    const g = gid !== null ? store.group(gid) : null;
    if (g && g.kind !== "trash") return { type: "group", id: gid, el: canvasEl.querySelector(`.group[data-id="${gid}"]`) };
    return null;
  }
  function setTagHover(t) {
    const el = t ? t.el : null;
    if (el === tHover) return;
    if (tHover) tHover.classList.remove("drop-target");
    if (el) el.classList.add("drop-target");
    tHover = el;
  }
  function tagCleanup() {
    document.removeEventListener("pointermove", tagMove);
    document.removeEventListener("pointerup", tagUp);
    document.removeEventListener("pointercancel", tagCleanup);
    document.removeEventListener("keydown", tagKey, true);
    setTagHover(null);
    if (tdrag) tdrag.ghost.remove();
    tpress = null;
    tdrag = null;
  }
  function tagMove(e) {
    if (!tdrag) {
      if (Math.hypot(e.clientX - tpress.x, e.clientY - tpress.y) < THRESHOLD) return;
      const ghost = document.createElement("div");
      ghost.className = "drag-ghost";
      ghost.textContent = "# " + tpress.name;
      overlayRoot.appendChild(ghost);
      tdrag = { ghost };
    }
    tdrag.ghost.style.transform = `translate(${e.clientX + 14}px, ${e.clientY + 14}px)`;
    setTagHover(tagTarget(e.clientX, e.clientY));
  }
  function tagUp(e) {
    const p = tpress;
    const was = !!tdrag;
    const t = was ? tagTarget(e.clientX, e.clientY) : null;
    tagCleanup();
    if (t) attachTag(p.id, t);
  }
  function tagKey(e) {
    if (e.key !== "Escape") return;
    e.stopPropagation();
    tagCleanup();
  }
  // Файл из выделения -> тег всем выделенным файлам; иначе только этому файлу.
  function attachTag(tagId, t) {
    let ids = [t.id];
    if (t.type === "file" && selection.has(t.id)) ids = selection.ids().filter((id) => store.file(id));
    const has = t.type === "group" ? (id) => (store.group(id) || {}).tags : (id) => (store.file(id) || {}).tags;
    ids = ids.filter((id) => !(has(id) || []).includes(tagId));
    if (!ids.length) return;
    conn.send("tag.attach", { tag_id: tagId, target: t.type, ids })
      .catch((err) => showToast(err.message, overlayRoot));
  }
  if (tagsEl) {
    tagsEl.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || tpress) return;
      const chip = e.target.closest && e.target.closest(".tags-row .tag");
      const tag = chip && store.tag(+chip.dataset.tag);
      if (!tag) return;
      tpress = { id: tag.id, name: tag.name, x: e.clientX, y: e.clientY };
      document.addEventListener("pointermove", tagMove);
      document.addEventListener("pointerup", tagUp);
      document.addEventListener("pointercancel", tagCleanup);
      document.addEventListener("keydown", tagKey, true);
    });
  }

  return { cancel: () => (cleanup(), tagCleanup()), assignFiles };
}
