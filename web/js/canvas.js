// Полотно: отрисовка только видимого (пул DOM-узлов), LOD, панорама, зум, группы.
import { layoutGroup, visibleBoxes } from "./layout.js";

const LOD_ZOOM = 0.35;
const DRAG_THRESHOLD = 3;
const CAMERA_SAVE_MS = 1000;
const MARGIN = 200; // запас вокруг экрана в экранных пикселях
const POOL_MAX = 600;

const keyOf = (kind, id) => kind + ":" + id;
const extBadge = (ext) => (ext || "").replace(/^\./, "").slice(0, 5).toUpperCase();

export function createCanvas(el, store, camera, conn) {
  const world = document.createElement("div");
  world.className = "world";
  el.appendChild(world);

  // ---------- раскладка: кэш по группам верхнего уровня ----------
  let roots = null; // [Box] верхнего уровня
  const rootCache = new Map(); // id -> Box (вместе с x,y, от которых посчитан)
  let index = null; // key -> Box
  const overrides = new Map(); // id -> {x,y} — оптимистичное положение при перетаскивании

  const originOf = (g) => overrides.get(g.id) || g;
  function ensureLayout() {
    if (roots) return roots;
    roots = [];
    for (const g of store.childGroups(null)) {
      const o = originOf(g);
      let b = rootCache.get(g.id);
      if (!b || b.x !== o.x || b.y !== o.y) {
        b = layoutGroup(g.id, store, o);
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
  const pool = { group: [], file: [], link: [] };

  function makeNode(kind) {
    const n = document.createElement("div");
    if (kind === "group") {
      n.className = "group";
      n.innerHTML =
        '<div class="group-header"><span class="chevron" aria-hidden="true"></span>' +
        '<span class="group-name"></span><span class="group-count"></span>' +
        '<span class="tags-slot"></span></div>';
    } else if (kind === "file") {
      n.className = "card card-file";
      n.innerHTML = '<span class="card-name"></span><span class="ext-badge"></span><span class="tags-slot"></span>';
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
    const count = store.groupFiles(g.id).length;
    const sig = [g.name, g.color, g.kind, collapsed, count, b.depth, lod].join("|");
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
  }
  function fillFile(n, b) {
    const f = store.file(b.id);
    if (!f) return;
    const sig = f.name + "|" + f.ext;
    if (n._sig === sig) return;
    n._sig = sig;
    n.dataset.id = f.id;
    n.title = f.name;
    n.querySelector(".card-name").textContent = f.name;
    const badge = n.querySelector(".ext-badge");
    badge.textContent = extBadge(f.ext);
    badge.hidden = !f.ext;
  }
  function fillLink(n, b) {
    const l = linkById(b.id);
    if (!l) return;
    const t = store.group(l.target_group_id);
    const name = t ? t.name : "?";
    if (n._sig === name) return;
    n._sig = name;
    n.dataset.id = l.id;
    n.title = "Ярлык на группу «" + name + "»";
    n.querySelector(".card-name").textContent = name;
  }
  let linkMap = null;
  const linkById = (id) => {
    if (!linkMap) linkMap = new Map(store.links().map((l) => [l.id, l]));
    return linkMap.get(id);
  };

  // ---------- отрисовка ----------
  let paused = false;
  let rafId = 0;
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
    const lod = zoom < LOD_ZOOM;
    let vis = visibleBoxes(ensureLayout(), viewportRect());
    if (lod) vis = vis.filter((b) => b.kind === "group" && b.depth === 0); // LOD: только рамки верхнего уровня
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
      const st = n.style;
      st.left = b.x + "px";
      st.top = b.y + "px";
      st.width = b.w + "px";
      st.height = b.h + "px";
      if (b.kind === "group") fillGroup(n, b, lod);
      else if (b.kind === "file") fillFile(n, b);
      else fillLink(n, b);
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

  store.subscribe(() => {
    if (!cameraLoaded && store.settings().camera) {
      cameraLoaded = true;
      applyingRemote = true;
      camera.set(store.settings().camera);
      applyingRemote = false;
    }
    for (const [id, o] of overrides) {
      const g = store.group(id);
      if (!g || o.done && g.x === o.x && g.y === o.y) overrides.delete(id);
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
  function deepestAt(screenPt, kind) {
    const p = camera.screenToWorld(screenPt);
    const inside = (b) => p.x >= b.x && p.x < b.x + b.w && p.y >= b.y && p.y < b.y + b.h;
    let found = null;
    const walk = (bs) => {
      for (let i = bs.length - 1; i >= 0; i--) {
        const b = bs[i];
        if (!inside(b)) continue;
        if (b.kind === kind) found = b.id;
        if (b.kind === "group") walk(b.children);
        return true;
      }
      return false;
    };
    walk(ensureLayout());
    return found;
  }
  const isHeaderHit = (target) => target.closest && target.closest(".group-header");
  const nodeOf = (target) => target.closest && target.closest(".group, .card");

  // ---------- жесты ----------
  let gesture = null;

  function toggleCollapse(id) {
    const g = store.group(id);
    if (!g) return;
    const next = !store.isCollapsed(id);
    store.applyPatch({ upsert: { groups: [{ ...g, collapsed: next }] } });
    conn.send("group.update", { id, collapsed: next }).catch((e) => {
      console.warn(e.message);
      const cur = store.group(id);
      if (cur) store.applyPatch({ upsert: { groups: [{ ...cur, collapsed: g.collapsed }] } });
    });
  }

  el.addEventListener("pointerdown", (e) => {
    if (gesture || paused) return;
    const pt = localPt(e);
    if (e.button === 1) {
      e.preventDefault();
      gesture = { type: "pan", last: pt };
    } else if (e.button === 0) {
      const header = isHeaderHit(e.target);
      const node = nodeOf(e.target);
      if (header) {
        const id = +header.parentElement.dataset.id;
        const g = store.group(id);
        if (!g) return;
        gesture = { type: "group", id, top: g.parent_id == null, start: pt, origin: { ...originOf(g) }, moved: false };
      } else if (!node || node.classList.contains("group")) {
        gesture = { type: "pan", last: pt };
      } else return; // карточки — задача выделения/перетаскивания
    } else return;
    el.setPointerCapture(e.pointerId);
    el.classList.add("grabbing");
  });

  el.addEventListener("pointermove", (e) => {
    if (!gesture) return;
    const pt = localPt(e);
    if (gesture.type === "pan") {
      camera.panBy(pt.x - gesture.last.x, pt.y - gesture.last.y);
      gesture.last = pt;
    } else if (gesture.type === "group") {
      const dx = pt.x - gesture.start.x;
      const dy = pt.y - gesture.start.y;
      if (!gesture.moved && Math.hypot(dx, dy) < DRAG_THRESHOLD) return;
      gesture.moved = true;
      if (!gesture.top) return; // вложенные группы двигаются только раскладкой
      const z = camera.get().zoom;
      overrides.set(gesture.id, { x: gesture.origin.x + dx / z, y: gesture.origin.y + dy / z });
      invalidateRoot(gesture.id);
      schedule();
    }
  });

  function endGesture(e, cancelled) {
    if (!gesture) return;
    const gs = gesture;
    gesture = null;
    el.classList.remove("grabbing");
    if (el.hasPointerCapture(e.pointerId)) el.releasePointerCapture(e.pointerId);
    if (gs.type !== "group") return;
    if (!gs.moved) {
      if (!cancelled) toggleCollapse(gs.id);
      return;
    }
    const o = overrides.get(gs.id);
    if (!o) return;
    if (cancelled) {
      overrides.delete(gs.id);
      invalidateRoot(gs.id);
      schedule();
      return;
    }
    o.done = true;
    const g = store.group(gs.id);
    if (g && g.x === o.x && g.y === o.y) overrides.delete(gs.id);
    conn.send("group.update", { id: gs.id, x: o.x, y: o.y }).catch((err) => {
      console.warn(err.message);
      if (overrides.get(gs.id) === o) overrides.delete(gs.id);
      invalidateRoot(gs.id);
      schedule();
    });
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

  el.addEventListener("dblclick", (e) => {
    if (paused || nodeOf(e.target)) return;
    const p = camera.screenToWorld(localPt(e));
    const name = window.prompt("Название новой группы:");
    if (!name || !name.trim()) return;
    conn.send("group.create", { parent_id: null, name: name.trim(), x: p.x, y: p.y })
      .catch((err) => window.alert(err.message));
  });

  schedule();

  // ---------- API для других задач ----------
  return {
    groupAt: (screenPt) => deepestAt(screenPt, "group"),
    fileAt: (screenPt) => (camera.get().zoom < LOD_ZOOM ? null : deepestAt(screenPt, "file")),
    boxOf: (id, kind = "group") => ensureIndex().get(keyOf(kind, id)) || null,
    focusGroup(id) {
      const b = ensureIndex().get(keyOf("group", id));
      if (!b) return;
      const vw = el.clientWidth || 1;
      const vh = el.clientHeight || 1;
      const fit = Math.min(vw / (b.w + 80), vh / (b.h + 80));
      const zoom = Math.max(0.05, Math.min(Math.max(camera.get().zoom, 0.6), fit));
      camera.animateTo({ x: b.x + b.w / 2 - vw / 2 / zoom, y: b.y + b.h / 2 - vh / 2 / zoom, zoom });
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
  };
}
