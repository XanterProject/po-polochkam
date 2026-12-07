// Панель нераспределённых: ленивое дерево источников, поиск по прочитанным уровням,
// виртуальный список видимых узлов, выдвижение.
import { rootKey } from "./store.js";
import { showToast } from "./toast.js";
import { displayName, displayExt, isRenamed } from "./names.js";

export const ROW_H = 28;
const OVERSCAN = 6;
const INDENT = 14;
const WAIT_TEXT = "Ждём окончания сканирования…";

export const UNSORTED_DIR = "Не распределённое";
export const UNSORTED_ROOT_LABEL = "Не распределённое (в назначении)";

const normPath = (p) => String(p || "").replace(/[\\/]+$/, "").replace(/\//g, "\\").toLowerCase();

// Подпись корня дерева: «Назначение\Не распределённое» — явная подпись, иначе сам путь.
export function rootLabel(path, destination) {
  if (destination && normPath(path) === normPath(destination) + "\\" + UNSORTED_DIR.toLowerCase()) {
    return UNSORTED_ROOT_LABEL;
  }
  return path;
}

const normExt = (e) => (e || "").replace(/^\./, "").toLowerCase();
const placedSelf = (f) => (f.group_id ?? null) !== null || (f.x != null && f.y != null);

export function visibleRange(scrollTop, viewH, total, rowH = ROW_H, overscan = OVERSCAN) {
  const start = Math.max(0, Math.floor(scrollTop / rowH) - overscan);
  const end = Math.min(total, Math.ceil((scrollTop + viewH) / rowH) + overscan);
  return [Math.min(start, end), end];
}

const word = (n, one, few, many) => {
  const m10 = n % 10;
  const m100 = n % 100;
  const w = m10 === 1 && m100 !== 11 ? one : m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14) ? few : many;
  return `${n} ${w}`;
};
export const filesWord = (n) => word(n, "файл", "файла", "файлов");
export const itemsWord = (n) => word(n, "элемент", "элемента", "элементов");

export function createSidebar({ store, selection, conn = null, root = document, overlayRoot = null, highlightMs = 2000 }) {
  const side = root.getElementById("sidebar");
  const toggle = root.getElementById("sidebar-toggle");
  const body = root.getElementById("sidebar-body");
  const list = root.getElementById("unsorted-list");
  const countEl = root.getElementById("unsorted-count");
  const toastRoot = () => overlayRoot || root.getElementById("overlay-root") || document.body;

  const controls = document.createElement("div");
  controls.className = "unsorted-controls";
  controls.innerHTML =
    '<input type="search" class="unsorted-search" placeholder="Поиск по имени" aria-label="Поиск по имени">' +
    '<div class="unsorted-hint">Ищет только в открытых папках</div>' +
    '<div class="unsorted-counter" aria-live="polite"></div>';
  body.insertBefore(controls, list);
  const search = controls.querySelector(".unsorted-search");
  const counter = controls.querySelector(".unsorted-counter");

  const inner = document.createElement("div");
  inner.className = "vl-inner";
  list.appendChild(inner);

  // состояние вида (не сохраняется)
  const expanded = new Set(); // id раскрытых папок
  const collapsedRoots = new Set(); // ключи свёрнутых источников
  const pending = new Map(); // id папки -> { state: "load" | "wait", req, promise }
  let highlightId = null;
  let highlightTimer = 0;

  let nodes = [];
  let total = 0;
  let seenSig = null;
  const rows = new Map(); // индекс -> узел DOM

  // ---------- модель видимых узлов ----------
  // Скрыт в дереве: разложен сам или папка преобразована в группу и в ней нет нераспределённых элементов.
  const hidden = (f) => placedSelf(f) || (f.converted_group_id != null && store.isConvertedHidden(f.id));
  function walk(items, depth, out) {
    let n = 0;
    for (const f of items) {
      if (hidden(f)) continue;
      n++;
      const isDir = f.kind === "dir";
      const open = isDir && expanded.has(f.id);
      out.push({ kind: isDir ? "dir" : "file", id: f.id, f, depth, open });
      if (open && f.loaded && walk(store.children(f.id), depth + 1, out) === 0) {
        out.push({ kind: "empty", depth: depth + 1, id: null, f: null, open: false });
      }
    }
    return n;
  }

  // Поиск: только прочитанные уровни; предки совпадений раскрыты автоматически.
  function walkSearch(items, depth, out, q) {
    let any = false;
    for (const f of items) {
      if (hidden(f)) continue;
      const isDir = f.kind === "dir";
      const sub = [];
      const subAny = isDir && f.loaded ? walkSearch(store.children(f.id), depth + 1, sub, q) : false;
      if (subAny || displayName(f).toLowerCase().includes(q)) {
        out.push({ kind: isDir ? "dir" : "file", id: f.id, f, depth, open: subAny });
        for (const s of sub) out.push(s);
        any = true;
      }
    }
    return any;
  }

  function buildNodes() {
    const q = search.value.trim().toLowerCase();
    const out = [];
    for (const r of store.roots()) {
      const top = store.children(null, r.key);
      if (q) {
        const sub = [];
        if (!walkSearch(top, 1, sub, q)) continue;
        out.push({ kind: "root", id: null, f: null, depth: 0, open: true, root: r });
        for (const s of sub) out.push(s);
        continue;
      }
      const open = !collapsedRoots.has(r.key);
      out.push({ kind: "root", id: null, f: null, depth: 0, open, root: r });
      if (open && walk(top, 1, out) === 0) {
        out.push({ kind: "empty", depth: 1, id: null, f: null, open: false });
      }
    }
    return out;
  }

  // ---------- отрисовка ----------
  function nodeKey(nd) {
    if (nd.kind === "root") return `r|${nd.root.key}|${nd.root.path}|${nd.open}|${store.settings().destination || ""}`;
    if (nd.kind === "empty") return `e|${nd.depth}`;
    const p = pending.get(nd.id);
    const f = nd.f;
    return `${nd.kind}|${f.id}|${nd.depth}|${f.name}|${f.new_name}|${f.rel_path}|${f.ext}|${nd.open}|${p ? p.state : ""}`;
  }

  function fillRow(n, nd) {
    n.className = "vl-row vl-" + nd.kind;
    n.style.paddingLeft = 8 + nd.depth * INDENT + "px";
    const [arrow, icon, name, mark, ext] = n.children;
    mark.hidden = true;
    mark.title = "";
    arrow.className = "row-arrow";
    arrow.textContent = "";
    ext.className = "row-ext";
    ext.textContent = "";
    delete n.dataset.id;
    delete n.dataset.kind;
    if (nd.kind === "root") {
      arrow.textContent = nd.open ? "▾" : "▸";
      icon.textContent = "📁";
      name.textContent = rootLabel(nd.root.path, store.settings().destination);
      n.title = nd.root.path;
      return;
    }
    if (nd.kind === "empty") {
      icon.textContent = "";
      name.textContent = "(пусто)";
      n.title = "";
      return;
    }
    const f = nd.f;
    n.dataset.id = f.id;
    n.dataset.kind = nd.kind;
    name.textContent = displayName(f);
    n.title = f.rel_path || f.name;
    if (isRenamed(f)) {
      mark.hidden = false;
      mark.title = f.name; // исходное имя
    }
    if (nd.kind === "dir") {
      const p = pending.get(f.id);
      icon.textContent = "📁";
      if (p) {
        arrow.classList.add("spin");
        n.classList.add("loading");
        if (p.state === "wait") {
          ext.textContent = WAIT_TEXT;
          ext.classList.add("row-wait");
        }
      } else {
        arrow.textContent = nd.open ? "▾" : "▸";
      }
    } else {
      icon.textContent = "";
      ext.textContent = normExt(displayExt(f)).toUpperCase();
    }
  }

  function renderRows() {
    const viewH = list.clientHeight || 600;
    const [a, b] = visibleRange(list.scrollTop, viewH, nodes.length);
    for (const [i, n] of rows) {
      if (i < a || i >= b) {
        n.remove();
        rows.delete(i);
      }
    }
    for (let i = a; i < b; i++) {
      const nd = nodes[i];
      let n = rows.get(i);
      if (!n) {
        n = document.createElement("div");
        n.innerHTML = '<span class="row-arrow"></span><span class="row-icon"></span><span class="row-name"></span><span class="rename-mark" hidden>✎</span><span class="row-ext"></span>';
        n.style.top = i * ROW_H + "px";
        n.style.height = ROW_H + "px";
        n.dataset.index = i;
        inner.appendChild(n);
        rows.set(i, n);
      }
      const key = nodeKey(nd);
      if (n._key !== key) {
        n._key = key;
        fillRow(n, nd);
      }
      n.classList.toggle("selected", nd.id !== null && selection.has(nd.id));
      n.classList.toggle("reveal", nd.id !== null && nd.id === highlightId);
    }
  }

  function updateCounter() {
    const shown = nodes.reduce((k, nd) => k + (nd.id !== null ? 1 : 0), 0);
    let t = search.value.trim() ? `${shown} из ${itemsWord(total)}` : itemsWord(total);
    if (selection.size()) t += ` · выбрано ${selection.size()}`;
    counter.textContent = t;
  }

  function build() {
    total = store.unsortedVisibleCount();
    countEl.textContent = String(total);
    nodes = buildNodes();
    inner.style.height = nodes.length * ROW_H + "px";
    for (const [i, n] of rows) {
      if (i >= nodes.length) {
        n.remove();
        rows.delete(i);
      }
    }
    renderRows();
    updateCounter();
  }
  // Слияние частых вызовов (ввод, патчи, раскрытие) в один на кадр.
  let frame = 0;
  const scheduleBuild = () => {
    if (!frame) frame = requestAnimationFrame(() => ((frame = 0), build()));
  };
  const sig = () => store.version() + "#" + (store.settings().sources || []).join("|") + "#" + (store.settings().destination || "");

  // ---------- раскрытие ----------
  // Ждёт, пока в store появится патч с loaded=true для папки (ack приходит раньше патча).
  function whenLoaded(id, ms = 8000) {
    return new Promise((resolve) => {
      let off = () => {};
      let t = 0;
      const done = (v) => {
        clearTimeout(t);
        off();
        resolve(v);
        return true;
      };
      const check = () => {
        const f = store.file(id);
        if (!f) return done(false);
        return f.loaded ? done(true) : false;
      };
      t = setTimeout(() => done(false), ms);
      if (!check()) off = store.subscribe(check);
    });
  }

  // Раскрыть папку: прочитанную — локально, иначе tree.expand со спиннером. Промис: true, если раскрыта.
  function expand(id) {
    const f = store.file(id);
    if (!f || f.kind !== "dir") return Promise.resolve(false);
    if (f.loaded) {
      expanded.add(id);
      scheduleBuild();
      return Promise.resolve(true);
    }
    if (pending.has(id)) return pending.get(id).promise;
    if (!conn) return Promise.resolve(false);
    const sent = conn.send("tree.expand", { file_id: id });
    const entry = { state: "load", req: sent.req, promise: null };
    entry.promise = sent
      .then(() => {
        expanded.add(id);
        return true;
      })
      .catch((err) => {
        showToast("Не удалось открыть папку: " + (err && err.message ? err.message : err), toastRoot());
        return false;
      })
      .finally(() => {
        pending.delete(id);
        scheduleBuild();
      });
    pending.set(id, entry);
    scheduleBuild();
    return entry.promise;
  }

  function toggleNode(nd) {
    if (nd.kind === "root") {
      if (collapsedRoots.has(nd.root.key)) collapsedRoots.delete(nd.root.key);
      else collapsedRoots.add(nd.root.key);
      scheduleBuild();
    } else if (nd.kind === "dir") {
      if (expanded.has(nd.id) && store.file(nd.id).loaded) {
        expanded.delete(nd.id);
        scheduleBuild();
      } else expand(nd.id);
    }
  }

  if (conn && conn.on) {
    conn.on("expand_wait", (m) => {
      for (const p of pending.values()) {
        if (p.req === m.req) {
          p.state = "wait";
          scheduleBuild();
        }
      }
    });
  }

  // ---------- reveal ----------
  function scrollToIndex(i) {
    const viewH = list.clientHeight || 600;
    const top = i * ROW_H;
    if (top < list.scrollTop || top + ROW_H > list.scrollTop + viewH) {
      list.scrollTop = Math.max(0, top - Math.floor(viewH / 2) + ROW_H / 2);
    }
    renderRows();
  }

  // Раскрыть путь к элементу (читая нераскрытые папки по очереди), прокрутить и подсветить на highlightMs.
  async function reveal(fileId) {
    let f = store.file(fileId);
    if (!f || store.isPlaced(fileId)) return false;
    if (side.classList.contains("collapsed")) {
      side.classList.remove("collapsed");
      toggle.setAttribute("aria-expanded", "true");
    }
    const chain = [];
    for (let p = f.parent_id; p != null; ) {
      const pf = store.file(p);
      if (!pf) break;
      chain.unshift(pf.id);
      p = pf.parent_id;
    }
    if (search.value) search.value = "";
    for (const id of chain) {
      if (!(await expand(id)) || !(await whenLoaded(id))) return false;
      expanded.add(id);
    }
    f = store.file(fileId);
    if (!f) return false;
    collapsedRoots.delete(rootKey(f.source_root));
    build();
    const idx = nodes.findIndex((nd) => nd.id === fileId);
    if (idx < 0) return false;
    scrollToIndex(idx);
    highlightId = fileId;
    clearTimeout(highlightTimer);
    highlightTimer = setTimeout(() => {
      highlightId = null;
      renderRows();
    }, highlightMs);
    renderRows();
    return true;
  }

  // ---------- события ----------
  store.subscribe(() => {
    const s = sig();
    if (s === seenSig) return;
    seenSig = s;
    scheduleBuild();
  });
  selection.onChange(() => {
    renderRows();
    updateCounter();
  });
  list.addEventListener("scroll", renderRows);
  search.addEventListener("input", () => {
    list.scrollTop = 0;
    scheduleBuild();
  });
  const nodeOf = (e) => {
    const row = e.target.closest && e.target.closest(".vl-row");
    return row ? nodes[+row.dataset.index] : null;
  };
  list.addEventListener("click", (e) => {
    const nd = nodeOf(e);
    if (!nd) return;
    if (nd.kind === "root" || (nd.kind === "dir" && e.target.closest(".row-arrow"))) toggleNode(nd);
  });
  list.addEventListener("dblclick", (e) => {
    const nd = nodeOf(e);
    if (nd && nd.kind === "dir") toggleNode(nd);
  });
  if (typeof ResizeObserver !== "undefined") new ResizeObserver(renderRows).observe(list);

  toggle.addEventListener("click", () => {
    const c = side.classList.toggle("collapsed");
    toggle.setAttribute("aria-expanded", String(!c));
  });

  seenSig = sig();
  build();
  return {
    ids: () => nodes.filter((nd) => nd.id !== null).map((nd) => nd.id),
    nodes: () => nodes.map((nd) => ({ kind: nd.kind, id: nd.id, depth: nd.depth, open: nd.open })),
    refresh: build,
    expand,
    reveal,
  };
}
