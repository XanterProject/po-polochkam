// Полотно: отрисовка только видимого (пул DOM-узлов), LOD, панорама, зум, группы.
import { layoutGroup, layoutVoid, visibleBoxes } from "./layout.js";
import { createGroupDrag } from "./groupdrag.js";
import { buildVoidIndex } from "./voidindex.js";
import * as modal from "./modal.js";
import { showToast } from "./toast.js";
import { fillChips } from "./tagsbar.js";
import { displayName, displayExt, isRenamed } from "./names.js";
import { newGroupColor } from "./prefs.js";

export const LOD_ZOOM = 0.35;
const FOCUS_MIN_ZOOM = 0.4; // focusGroup не уводит в LOD
const DRAG_THRESHOLD = 3;
const GRID_CELL = 24; // клетка фона в мировых px
const GRID_MAJOR = 5; // крупная линия каждые 5 клеток
const GRID_MIN_PX = 8; // клетка мельче — её линии не рисуются
const CAMERA_SAVE_MS = 1000;
const MARGIN = 200; // запас вокруг экрана в экранных пикселях
const POOL_MAX = 600;

const keyOf = (kind, id) => kind + ":" + id;
const extBadge = (ext) => (ext || "").replace(/^\./, "").slice(0, 5).toUpperCase();

// Фон в клетку из камеры: размеры слоёв (2 крупных, 2 мелких) и сдвиг; coarse — без мелких, off — без клетки.
const r3 = (v) => Math.round(v * 1000) / 1000 || 0; // без хвостов 16.799999… и без -0
export function gridCss({ x, y, zoom }) {
  const minor = r3(GRID_CELL * zoom);
  const major = r3(GRID_CELL * GRID_MAJOR * zoom);
  const M = `${major}px ${major}px`;
  const m = `${minor}px ${minor}px`;
  return { size: [M, M, m, m].join(", "), position: `${r3(-x * zoom)}px ${r3(-y * zoom)}px`, coarse: minor < GRID_MIN_PX, off: major < GRID_MIN_PX };
}

export function createCanvas(el, store, camera, conn) {
  const world = document.createElement("div");
  world.className = "world";
  el.appendChild(world);

  // ---------- раскладка: кэш по группам верхнего уровня ----------
  let roots = null; // [Box] верхнего уровня
  const rootCache = new Map(); // id -> Box (вместе с x,y, от которых посчитан)
  let index = null; // key -> Box
  const overrides = new Map(); // id -> {x,y} — оптимистичное положение при перетаскивании
  const sizes = new Map(); // id -> {w?,h?} — оптимистичный размер при перетаскивании края

  const originOf = (g) => overrides.get(g.id) || g;
  const sizeOf = (g) => {
    const o = sizes.get(g.id);
    return o ? { w: o.w !== undefined ? o.w : g.w, h: o.h !== undefined ? o.h : g.h } : g;
  };
  const rootOf = (id) => {
    let g = store.group(id);
    for (let n = 0; g && g.parent_id != null && n < 200; n++) g = store.group(g.parent_id);
    return g ? g.id : id;
  };
  // Карточки «в пустоте»: свой кэш по версии store (жесты групп его не сбрасывают) и индекс по корзинам.
  let voidCache = null;
  function voids() {
    const v = store.version();
    if (!voidCache || voidCache.ver !== v) voidCache = { ver: v, idx: buildVoidIndex(layoutVoid(store)) };
    return voidCache.idx;
  }
  // Корни: группы верхнего уровня.
  function ensureLayout() {
    if (roots) return roots;
    roots = [];
    for (const g of store.childGroups(null)) {
      const o = originOf(g);
      let b = rootCache.get(g.id);
      if (!b || b.x !== o.x || b.y !== o.y) {
        b = layoutGroup(g.id, store, o, sizeOf);
        rootCache.set(g.id, b);
      }
      roots.push(b);
    }
    return roots;
  }
  function ensureIndex() {
    if (index) return index;
    index = new Map();
    const walk = (bs) => {
      for (const b of bs) {
        index.set(keyOf(b.kind, b.id), b);
        if (b.children.length) walk(b.children);
      }
    };
    walk(ensureLayout());
    return index;
  }
  const invalidateAll = () => {
    rootCache.clear();
    roots = null;
    index = null;
  };
  const invalidateRoot = (id) => {
    rootCache.delete(id);
    roots = null;
    index = null;
  };

  // ---------- пул узлов ----------
  const active = new Map(); // key -> element
  const pool = { group: [], file: [], link: [], cluster: [] };

  function makeNode(kind) {
    const n = document.createElement("div");
    if (kind === "group") {
      n.className = "group";
      n.innerHTML =
        '<div class="group-header"><span class="chevron" aria-hidden="true"></span>' +
        '<span class="group-name"></span><span class="group-count"></span>' +
        '<span class="tags-slot"></span></div>' +
        '<div class="rz rz-e" data-edge="e"></div><div class="rz rz-s" data-edge="s"></div><div class="rz rz-se" data-edge="se"></div>';
    } else if (kind === "file") {
      n.className = "card card-file";
      n.innerHTML = '<span class="card-icon" aria-hidden="true">📁</span><span class="card-name"></span>' +
        '<span class="rename-mark" hidden>✎</span><span class="tags-slot"></span><span class="ext-badge"></span>';
    } else if (kind === "cluster") {
      n.className = "void-cluster";
    } else {
      n.className = "card card-link";
      n.innerHTML = '<span class="link-arrow" aria-hidden="true">↗</span><span class="card-name"></span>';
    }
    n.dataset.kind = kind;
    return n;
  }
  function take(kind) {
    const n = pool[kind].pop() || makeNode(kind);
    n.classList.add("fresh"); // без анимации высоты при первом показе
    n._sig = "";
    n._box = null;
    return n;
  }
  function release(key, n) {
    active.delete(key);
    n.remove();
    if (pool[n.dataset.kind].length < POOL_MAX) pool[n.dataset.kind].push(n);
  }

  function fillGroup(n, b, lod) {
    const g = store.group(b.id);
    if (!g) return;
    const collapsed = store.isCollapsed(g.id);
    const count = store.groupFileCount(g.id); // вместе с подгруппами
    const tags = store.groupTags(g.id);
    const tsig = tags.map((t) => t.id + ":" + t.name).join(",");
    const sig = [g.name, g.color, g.kind, collapsed, count, b.depth, lod, tsig].join("|");
    if (n._sig === sig) return;
    n._sig = sig;
    n.dataset.id = g.id;
    n.classList.toggle("trash", g.kind === "trash");
    n.classList.toggle("collapsed", collapsed);
    n.classList.toggle("top", b.depth === 0);
    n.classList.toggle("lod", lod);
    if (g.color) n.style.setProperty("--gc", g.color);
    else n.style.removeProperty("--gc");
    n.style.zIndex = String(b.depth);
    n.querySelector(".group-name").textContent = g.name;
    n.querySelector(".group-count").textContent = String(count);
    n.querySelector(".group-header").title = `${g.name} — файлов: ${count}`;
    n.querySelector(".chevron").textContent = collapsed ? "▸" : "▾";
    fillChips(n.querySelector(".tags-slot"), tags);
  }
  function fillFile(n, b) {
    const f = store.file(b.id);
    if (!f) return;
    n.classList.toggle("selected", !!(api.isSelected && api.isSelected(f.id)));
    const tags = store.fileTags(f.id);
    const dir = f.kind === "dir";
    const sig = [f.name, f.new_name, f.ext, dir, !!b.void, tags.map((t) => t.id + ":" + t.name).join(",")].join("|");
    if (n._sig === sig) return;
    n._sig = sig;
    n.dataset.id = f.id;
    n.title = f.name; // у переименованного — исходное имя
    n.classList.toggle("card-dir", dir);
    n.classList.toggle("void", !!b.void);
    n.querySelector(".card-icon").hidden = !dir;
    n.querySelector(".card-name").textContent = displayName(f);
    const mark = n.querySelector(".rename-mark");
    mark.hidden = !isRenamed(f);
    mark.title = isRenamed(f) ? f.name : "";
    const badge = n.querySelector(".ext-badge");
    const ext = displayExt(f);
    badge.textContent = dir ? "" : extBadge(ext);
    badge.hidden = dir || !ext;
    fillChips(n.querySelector(".tags-slot"), tags);
  }
  function fillLink(n, b) {
    const l = linkById(b.id);
    if (!l) return;
    const t = store.group(l.target_group_id);
    const name = t ? t.name : "?";
    const hl = highlightId === l.id;
    n.classList.toggle("highlight", hl);
    const sig = name + "|" + hl;
    if (n._sig === sig) return;
    n._sig = sig;
    n.dataset.id = l.id;
    n.title = "Ярлык на группу «" + name + "»";
    n.querySelector(".card-name").textContent = name;
  }
  let highlightId = null;
  let highlightTimer = 0;
  let linkMap = null;
  const linkById = (id) => {
    if (!linkMap) linkMap = new Map(store.links().map((l) => [l.id, l]));
    return linkMap.get(id);
  };

  // ---------- отрисовка ----------
  let paused = false;
  let rafId = 0;
  let gridKey = "";
  const schedule = () => {
    if (!rafId && !paused) rafId = requestAnimationFrame(render);
  };

  function viewportRect() {
    const { zoom } = camera.get();
    const tl = camera.screenToWorld({ x: -MARGIN, y: -MARGIN });
    return { x: tl.x, y: tl.y, w: (el.clientWidth + 2 * MARGIN) / zoom, h: (el.clientHeight + 2 * MARGIN) / zoom };
  }

  function render() {
    rafId = 0;
    if (paused) return;
    const { x, y, zoom } = camera.get();
    world.style.transform = `translate(${-x * zoom}px, ${-y * zoom}px) scale(${zoom})`;
    world.style.setProperty("--z", String(zoom));
    const gkey = x + "," + y + "," + zoom;
    if (gkey !== gridKey) { // фон пересчитывается только при движении камеры
      gridKey = gkey;
      const grid = gridCss({ x, y, zoom });
      el.classList.add("grid");
      el.classList.toggle("grid-coarse", grid.coarse);
      el.classList.toggle("grid-off", grid.off);
      el.style.backgroundSize = grid.size;
      el.style.backgroundPosition = [grid.position, grid.position, grid.position, grid.position].join(", ");
    }
    const lod = zoom < LOD_ZOOM;
    // LOD: только рамки верхнего уровня, вглубь не обходим
    const rect = viewportRect();
    const vis = visibleBoxes(ensureLayout(), rect, lod ? 0 : Infinity);
    // в пустоте: в LOD — скопления по крупной сетке, иначе — только карточки из видимых корзин
    if (lod) for (const c of voids().clusters(rect)) vis.push(c);
    else voids().query(rect, vis);
    const seen = new Set();
    for (const b of vis) {
      const key = keyOf(b.kind, b.id);
      seen.add(key);
      let n = active.get(key);
      if (!n) {
        n = take(b.kind);
        active.set(key, n);
        world.appendChild(n);
      } else n.classList.remove("fresh");
      const old = n._box;
      if (old !== b) {
        const st = n.style;
        if (!old || old.x !== b.x) st.left = b.x + "px";
        if (!old || old.y !== b.y) st.top = b.y + "px";
        if (!old || old.w !== b.w) st.width = b.w + "px";
        if (!old || old.h !== b.h) st.height = b.h + "px";
        n._box = b;
      }
      if (b.kind === "group") fillGroup(n, b, lod);
      else if (b.kind === "file") fillFile(n, b);
      else if (b.kind === "cluster") {
        if (n._sig !== b.n) {
          n._sig = b.n;
          n.title = "Элементов в пустоте: " + b.n;
        }
      } else fillLink(n, b);
    }
    for (const [key, n] of active) if (!seen.has(key)) release(key, n);
  }

  // ---------- камера: начальное значение из настроек и сохранение ----------
  let cameraLoaded = false;
  let applyingRemote = false;
  let saveTimer = 0;
  camera.onChange(() => {
    schedule();
    if (applyingRemote) return;
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => {
      conn.send("settings.set", { camera: camera.get() }).catch((e) => console.warn(e.message));
    }, CAMERA_SAVE_MS);
  });

  let seenVersion = -1;
  store.subscribe(() => {
    if (!cameraLoaded && store.loaded()) {
      cameraLoaded = true; // только первый snapshot; дальнейшие эхо настроек камеру не трогают
      const c = store.settings().camera;
      if (c) {
        applyingRemote = true;
        camera.set(c);
        applyingRemote = false;
      }
    }
    if (store.version() === seenVersion) return; // прогресс скана, тема, эхо камеры
    seenVersion = store.version();
    for (const [id, o] of overrides) {
      const g = store.group(id);
      if (!g || g.parent_id != null || o.done && g.x === o.x && g.y === o.y) overrides.delete(id);
    }
    for (const [id, o] of sizes) {
      const g = store.group(id);
      if (!g || o.done && (o.w === undefined || g.w === o.w) && (o.h === undefined || g.h === o.h)) sizes.delete(id);
    }
    linkMap = null;
    invalidateAll();
    schedule();
  });
  if (typeof ResizeObserver !== "undefined") new ResizeObserver(schedule).observe(el);

  // ---------- попадание ----------
  const localPt = (e) => {
    const r = el.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  };
  // В LOD видны только корни — глубже не ищем.
  function deepestAt(screenPt, kind, excludeId = null) {
    const p = camera.screenToWorld(screenPt);
    const maxDepth = camera.get().zoom < LOD_ZOOM ? 0 : Infinity;
    const inside = (b) => p.x >= b.x && p.x < b.x + b.w && p.y >= b.y && p.y < b.y + b.h;
    if (maxDepth > 0) {
      const v = voids().at(p); // карточка в пустоте лежит поверх групп
      if (v) return kind === "file" ? v.id : null;
    }
    let found = null;
    const walk = (bs, depth) => {
      for (let i = bs.length - 1; i >= 0; i--) {
        const b = bs[i];
        if (!inside(b) || (b.kind === "group" && b.id === excludeId)) continue;
        if (b.kind === kind) found = b.id;
        if (b.kind === "group" && depth < maxDepth) walk(b.children, depth + 1);
        return;
      }
    };
    walk(ensureLayout(), 0);
    return found;
  }
  const isHeaderHit = (target) => target.closest && target.closest(".group-header");
  const nodeOf = (target) => target.closest && target.closest(".group, .card");

  // ---------- жесты ----------
  let gesture = null;

  // Оптимистично: сразу в store, на ошибке — откат.
  function setCollapsed(groups, value) {
    if (!groups.length) return;
    store.applyPatch({ upsert: { groups: groups.map((g) => ({ ...g, collapsed: value })) } });
    for (const g of groups) {
      conn.send("group.update", { id: g.id, collapsed: value }).catch((e) => {
        console.warn(e.message);
        const cur = store.group(g.id);
        if (cur) store.applyPatch({ upsert: { groups: [{ ...cur, collapsed: g.collapsed }] } });
      });
    }
  }
  function toggleCollapse(id) {
    const g = store.group(id);
    if (g) setCollapsed([g], !store.isCollapsed(id));
  }

  const gdrag = createGroupDrag({
    el, store, camera, conn, positions: overrides, sizes, originOf, rootOf, invalidateRoot, schedule,
    groupAt: (pt, excludeId) => deepestAt(pt, "group", excludeId),
    boxOf: (id) => ensureIndex().get(keyOf("group", id)) || null,
    toggleCollapse,
    expand: (id) => api.expandGroup(id),
  });
  // окно потеряло фокус посреди жеста — отмена (призрак убирается, оптимистичное положение откатывается)
  window.addEventListener("blur", () => {
    if (gesture) endGesture({ pointerId: -1, clientX: 0, clientY: 0 }, true);
  });

  el.addEventListener("pointerdown", (e) => {
    if (gesture || paused) return;
    if (e.target.closest && e.target.closest(".tag-x")) return; // «×» на чипе — это клик, не жест
    const pt = localPt(e);
    if (e.button === 1) {
      e.preventDefault();
      gesture = { type: "pan", last: pt, start: pt, moved: true };
    } else if (e.button === 0) {
      const handle = e.target.closest && e.target.closest(".rz");
      const header = isHeaderHit(e.target);
      const node = nodeOf(e.target);
      if (handle || header) {
        const id = +(handle || header).parentElement.dataset.id;
        const ok = handle ? gdrag.startResize(id, handle.dataset.edge, pt) : gdrag.startMove(id, pt);
        if (!ok) return;
        gesture = { type: "group" };
        world.classList.add("moving"); // перенос/ресайз группы идёт без анимации положения
      } else if (!node || node.classList.contains("group")) {
        // хук выделения рамкой (Shift+перетаскивание); вернул true — жест его
        if (e.shiftKey && api.onBackgroundDrag && api.onBackgroundDrag(e, pt)) return;
        gesture = { type: "pan", last: pt, start: pt, moved: false };
      } else return; // карточки — задача выделения/перетаскивания
    } else return;
    try {
      el.setPointerCapture(e.pointerId);
    } catch (_) {
      // синтетическое событие без активного указателя
    }
    el.classList.add("grabbing");
  });

  el.addEventListener("pointermove", (e) => {
    if (!gesture) return;
    const pt = localPt(e);
    if (gesture.type === "pan") {
      if (!gesture.moved && Math.hypot(pt.x - gesture.start.x, pt.y - gesture.start.y) < DRAG_THRESHOLD) return;
      gesture.moved = true;
      camera.panBy(pt.x - gesture.last.x, pt.y - gesture.last.y);
      gesture.last = pt;
    } else gdrag.move(pt, { x: e.clientX, y: e.clientY });
  });

  function endGesture(e, cancelled) {
    if (!gesture) return;
    const gs = gesture;
    gesture = null;
    el.classList.remove("grabbing");
    world.classList.remove("moving");
    if (el.hasPointerCapture(e.pointerId)) el.releasePointerCapture(e.pointerId);
    if (gs.type === "group") gdrag.end(localPt(e), cancelled);
    else if (!gs.moved && !cancelled && api.onBackgroundClick) api.onBackgroundClick(); // клик по пустому месту
  }
  el.addEventListener("pointerup", (e) => endGesture(e, false));
  el.addEventListener("pointercancel", (e) => endGesture(e, true));
  el.addEventListener("auxclick", (e) => e.button === 1 && e.preventDefault());

  el.addEventListener("wheel", (e) => {
    e.preventDefault();
    if (paused) return;
    const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 400 : 1;
    camera.zoomAt(localPt(e), Math.exp(-e.deltaY * unit * 0.0015));
  }, { passive: false });

  el.addEventListener("dblclick", async (e) => {
    if (paused) return;
    // двойной клик по карточке (файл или папка, в группе или в пустоте) — окно свойств
    const card = e.target.closest && e.target.closest(".card-file");
    const fid = card ? +card.dataset.id : nodeOf(e.target) ? null : api.fileAt(localPt(e));
    if (fid !== null && fid !== undefined) {
      if (store.file(fid) && api.onOpenCard) api.onOpenCard(fid);
      return;
    }
    // target после setPointerCapture — сам el, поэтому попадание считаем по раскладке
    if (nodeOf(e.target) || deepestAt(localPt(e), "group") !== null) return;
    const p = camera.screenToWorld(localPt(e));
    const name = await modal.prompt("Название новой группы:", "");
    if (name === null || !name.trim()) return;
    conn.send("group.create", { parent_id: null, name: name.trim(), x: p.x, y: p.y, color: newGroupColor() })
      .catch((err) => showToast(err.message));
  });

  schedule();

  // ---------- API для других задач ----------
  const api = {
    onBackgroundDrag: null, // (pointerEvent, localPt) => boolean — выделение рамкой
    onBackgroundClick: null, // () => void — клик (без перетаскивания) по пустому месту
    onOpenCard: null, // (fileId) => void — двойной клик по карточке файла или папки
    isSelected: null, // (fileId) => boolean — подсветка выделенных карточек
    groupAt: (screenPt) => deepestAt(screenPt, "group"),
    fileAt: (screenPt) => (camera.get().zoom < LOD_ZOOM ? null : deepestAt(screenPt, "file")),
    boxOf: (id, kind = "group") =>
      ensureIndex().get(keyOf(kind, id)) || (kind === "file" && voids().byId.get(id)) || null,
    // Свёрнутая группа раскрывается (оптимистично): брошенное в неё остаётся видно.
    expandGroup(id) {
      const g = store.group(id);
      if (g && store.isCollapsed(id)) setCollapsed([g], false);
    },
    // Свёрнутые предки целевой группы раскрываются (оптимистично, как по клику на шапку).
    // Зум не ниже FOCUS_MIN_ZOOM; слишком большая группа выравнивается левым верхним углом.
    focusGroup(id) {
      const up = [];
      for (let g = store.group(id); g && g.parent_id != null;) {
        g = store.group(g.parent_id);
        if (g && store.isCollapsed(g.id)) up.push(g);
      }
      setCollapsed(up, false);
      const b = ensureIndex().get(keyOf("group", id));
      if (!b) return;
      const vw = el.clientWidth || 1;
      const vh = el.clientHeight || 1;
      const M = 40;
      const fit = Math.min(vw / (b.w + 2 * M), vh / (b.h + 2 * M));
      const zoom = Math.max(FOCUS_MIN_ZOOM, Math.min(Math.max(camera.get().zoom, 0.6), fit));
      const x = b.w * zoom + 2 * M > vw ? b.x - M / zoom : b.x + b.w / 2 - vw / 2 / zoom;
      const y = b.h * zoom + 2 * M > vh ? b.y - M / zoom : b.y + b.h / 2 - vh / 2 / zoom;
      camera.animateTo({ x, y, zoom });
    },
    toggleCollapse,
    // Мировая точка в центре видимой части полотна (куда ставить новую группу без точки клика).
    viewCenter() {
      return camera.screenToWorld({ x: (el.clientWidth || 0) / 2, y: (el.clientHeight || 0) / 2 });
    },
    // Показывает карточку-ярлык: раскрывает контейнер, подводит камеру, подсвечивает на пару секунд.
    revealLink(id) {
      const l = store.links().find((x) => x.id === id);
      if (!l) return;
      const cont = store.group(l.container_group_id);
      if (cont && store.isCollapsed(cont.id)) setCollapsed([cont], false);
      highlightId = id;
      clearTimeout(highlightTimer);
      highlightTimer = setTimeout(() => {
        highlightId = null;
        schedule();
      }, 3000);
      const b = ensureIndex().get(keyOf("link", id));
      if (b) {
        const z = Math.max(camera.get().zoom, 0.6);
        const vw = el.clientWidth || 1;
        const vh = el.clientHeight || 1;
        camera.animateTo({ x: b.x + b.w / 2 - vw / 2 / z, y: b.y + b.h / 2 - vh / 2 / z, zoom: z });
      }
      schedule();
    },
    pause() {
      paused = true;
      if (rafId) cancelAnimationFrame(rafId);
      rafId = 0;
      world.style.display = "none";
    },
    resume() {
      paused = false;
      world.style.display = "";
      schedule();
    },
    render: schedule,
    // Отрисовать запланированный кадр сразу (тесты производительности).
    flush() {
      if (!rafId) return;
      cancelAnimationFrame(rafId);
      render();
    },
  };
  return api;
}
