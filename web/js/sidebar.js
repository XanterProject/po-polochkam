// Панель нераспределённых: поиск, фильтр по расширению, виртуальный список, выдвижение.
export const ROW_H = 28;
const OVERSCAN = 6;
const NOEXT = "noext";

const normExt = (e) => (e || "").replace(/^\./, "").toLowerCase();

export function filterFiles(files, query, ext) {
  const q = (query || "").trim().toLowerCase();
  if (!q && !ext) return files;
  return files.filter((f) => {
    if (q && !f.name.toLowerCase().includes(q)) return false;
    if (ext && (normExt(f.ext) || NOEXT) !== ext) return false;
    return true;
  });
}

export function extensionsOf(files) {
  return [...new Set(files.map((f) => normExt(f.ext)))].sort((a, b) => a.localeCompare(b, "ru"));
}

export function visibleRange(scrollTop, viewH, total, rowH = ROW_H, overscan = OVERSCAN) {
  const start = Math.max(0, Math.floor(scrollTop / rowH) - overscan);
  const end = Math.min(total, Math.ceil((scrollTop + viewH) / rowH) + overscan);
  return [Math.min(start, end), end];
}

export function filesWord(n) {
  const m10 = n % 10;
  const m100 = n % 100;
  const w = m10 === 1 && m100 !== 11 ? "файл" : m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14) ? "файла" : "файлов";
  return `${n} ${w}`;
}

export function createSidebar({ store, selection, root = document }) {
  const side = root.getElementById("sidebar");
  const toggle = root.getElementById("sidebar-toggle");
  const body = root.getElementById("sidebar-body");
  const list = root.getElementById("unsorted-list");
  const countEl = root.getElementById("unsorted-count");

  const controls = document.createElement("div");
  controls.className = "unsorted-controls";
  controls.innerHTML =
    '<input type="search" class="unsorted-search" placeholder="Поиск по имени" aria-label="Поиск по имени">' +
    '<select class="unsorted-ext" aria-label="Расширение"></select>' +
    '<div class="unsorted-counter" aria-live="polite"></div>';
  body.insertBefore(controls, list);
  const search = controls.querySelector(".unsorted-search");
  const extSel = controls.querySelector(".unsorted-ext");
  const counter = controls.querySelector(".unsorted-counter");

  const inner = document.createElement("div");
  inner.className = "vl-inner";
  list.appendChild(inner);

  let filtered = [];
  let extSig = null;
  let seenVersion = -1;
  const rows = new Map(); // индекс -> узел

  function buildExtOptions(all) {
    const exts = extensionsOf(all);
    const sig = exts.join("|");
    if (sig === extSig) return;
    extSig = sig;
    const cur = extSel.value;
    extSel.innerHTML = "";
    const add = (value, label) => {
      const o = document.createElement("option");
      o.value = value;
      o.textContent = label;
      extSel.appendChild(o);
    };
    add("", "все");
    for (const e of exts) add(e || NOEXT, e ? "." + e : "без расширения");
    extSel.value = [...extSel.options].some((o) => o.value === cur) ? cur : "";
  }

  function renderRows() {
    const viewH = list.clientHeight || 600;
    const [a, b] = visibleRange(list.scrollTop, viewH, filtered.length);
    for (const [i, n] of rows) {
      if (i < a || i >= b) {
        n.remove();
        rows.delete(i);
      }
    }
    for (let i = a; i < b; i++) {
      const f = filtered[i];
      let n = rows.get(i);
      if (!n) {
        n = document.createElement("div");
        n.className = "vl-row";
        n.innerHTML = '<span class="row-name"></span><span class="row-ext"></span>';
        n.style.top = i * ROW_H + "px";
        n.style.height = ROW_H + "px";
        n.dataset.index = i;
        inner.appendChild(n);
        rows.set(i, n);
      }
      const key = `${f.id}|${f.name}|${f.rel_path}|${f.ext}`;
      if (n._key !== key) {
        n._key = key;
        n.dataset.id = f.id;
        n.title = f.rel_path || f.name;
        n.firstChild.textContent = f.name;
        n.lastChild.textContent = normExt(f.ext).toUpperCase();
      }
      n.classList.toggle("selected", selection.has(f.id));
    }
  }

  let total = 0;
  function updateCounter() {
    let t =
      filtered.length !== total ? `${filtered.length} из ${filesWord(total)}` : filesWord(total);
    if (selection.size()) t += ` · выбрано ${selection.size()}`;
    counter.textContent = t;
  }

  // Фильтрация без пересборки узлов: строки переиспользуются по индексу.
  function refilter() {
    filtered = filterFiles(store.unsorted(), search.value, extSel.value);
    inner.style.height = filtered.length * ROW_H + "px";
    for (const [i, n] of rows) {
      if (i >= filtered.length) {
        n.remove();
        rows.delete(i);
      }
    }
    renderRows();
    updateCounter();
  }
  // Слияние частых вызовов (ввод, патчи) в один на кадр.
  let frame = 0;
  const scheduleRefilter = () => {
    if (!frame) frame = requestAnimationFrame(() => ((frame = 0), refilter()));
  };
  function onStore() {
    const all = store.unsorted();
    total = all.length;
    countEl.textContent = String(total);
    buildExtOptions(all); // только при изменении данных
    scheduleRefilter();
  }

  store.subscribe(() => {
    if (store.version() === seenVersion) return;
    seenVersion = store.version();
    onStore();
  });
  selection.onChange(() => {
    renderRows();
    updateCounter();
  });
  list.addEventListener("scroll", renderRows);
  search.addEventListener("input", () => {
    list.scrollTop = 0;
    scheduleRefilter();
  });
  extSel.addEventListener("change", () => {
    list.scrollTop = 0;
    scheduleRefilter();
  });
  if (typeof ResizeObserver !== "undefined") new ResizeObserver(renderRows).observe(list);

  toggle.addEventListener("click", () => {
    const c = side.classList.toggle("collapsed");
    toggle.setAttribute("aria-expanded", String(!c));
  });

  onStore();
  refilter();
  return { ids: () => filtered.map((f) => f.id), refresh: refilter };
}
