// Клиентское состояние: snapshot/patch и селекторы.
import { displayName } from "./names.js";

const AUTO_COLLAPSE = 50;
const collator = new Intl.Collator("ru", { numeric: true, sensitivity: "base" });
const byName = (a, b) => collator.compare(a.name, b.name);
// элементы (файлы и папки) — по отображаемому имени
const byItemName = (a, b) => collator.compare(displayName(a), displayName(b));
// папки раньше файлов, внутри — по имени
const byTree = (a, b) => (a.kind === "dir" ? 0 : 1) - (b.kind === "dir" ? 0 : 1) || byItemName(a, b);
// ключ источника: как scanner._key (без регистра, слэши и хвост нормализованы)
export const rootKey = (p) => (p || "").replace(/\//g, "\\").replace(/(?<=.)\\+$/, "").toLowerCase();
const isPlacedSelf = (f) => (f.group_id ?? null) !== null || (f.x != null && f.y != null);

export function createStore() {
  let settings = {};
  let serverVersion = ""; // версия программы из snapshot
  let scan = { running: false, scanned: 0 };
  const maps = { groups: new Map(), files: new Map(), tags: new Map(), links: new Map() };
  const subs = new Set();
  // кэш индексов сбрасывается при любом изменении
  let cache = null;
  let version = 0; // растёт при изменении сущностей (не настроек и не прогресса скана)
  let loaded = false; // получен хотя бы один snapshot

  const notify = () => {
    for (const fn of [...subs]) fn();
  };
  const changed = (dataChanged = true) => {
    if (dataChanged) {
      cache = null;
      version++;
    }
    notify();
  };
  const idx = () => {
    if (cache) return cache;
    const filesByGroup = new Map();
    const childrenByParent = new Map();
    const usage = new Map();
    const linksByContainer = new Map();
    const byParent = new Map(); // id папки -> дети
    const topBySource = new Map(); // ключ источника -> элементы первого уровня
    const voidItems = []; // лежат в пустоте полотна
    for (const f of maps.files.values()) {
      if ((f.group_id ?? null) === null && f.x != null && f.y != null) voidItems.push(f);
      const k = f.group_id ?? null;
      if (!filesByGroup.has(k)) filesByGroup.set(k, []);
      filesByGroup.get(k).push(f);
      const pid = f.parent_id ?? null;
      const m = pid === null ? topBySource : byParent;
      const mk = pid === null ? rootKey(f.source_root) : pid;
      if (!m.has(mk)) m.set(mk, []);
      m.get(mk).push(f);
    }
    for (const g of maps.groups.values()) {
      const k = g.parent_id ?? null;
      if (!childrenByParent.has(k)) childrenByParent.set(k, []);
      childrenByParent.get(k).push(g);
      for (const t of g.tags || []) usage.set(t, (usage.get(t) || 0) + 1);
    }
    for (const l of maps.links.values()) {
      if (!linksByContainer.has(l.container_group_id)) linksByContainer.set(l.container_group_id, []);
      linksByContainer.get(l.container_group_id).push(l);
    }
    const targetName = (l) => (maps.groups.get(l.target_group_id) || { name: "" }).name;
    for (const arr of filesByGroup.values()) arr.sort(byItemName);
    for (const arr of byParent.values()) arr.sort(byTree);
    for (const arr of topBySource.values()) arr.sort(byTree);
    for (const arr of childrenByParent.values()) arr.sort(byName);
    for (const arr of linksByContainer.values()) arr.sort((a, b) => collator.compare(targetName(a), targetName(b)));
    return (cache = {
      filesByGroup, childrenByParent, usage, linksByContainer, byParent, topBySource, voidItems,
      totals: new Map(), placed: new Map(), visible: null, convHidden: new Map(),
    });
  };
  const fill = (m, arr) => {
    m.clear();
    for (const x of arr || []) m.set(x.id, x);
  };

  return {
    applySnapshot(s) {
      settings = { ...(s.settings || {}) };
      serverVersion = s.version ? String(s.version) : serverVersion;
      scan = { ...(s.scan || { running: false, scanned: 0 }) };
      for (const k of Object.keys(maps)) fill(maps[k], s[k]);
      loaded = true;
      changed();
    },
    applyPatch(p) {
      let data = false;
      for (const k of Object.keys(maps)) {
        for (const x of (p.upsert && p.upsert[k]) || []) {
          maps[k].set(x.id, x);
          data = true;
        }
        for (const id of (p.remove && p.remove[k]) || []) {
          maps[k].delete(id);
          data = true;
        }
      }
      if (p.settings) settings = { ...settings, ...p.settings };
      changed(data);
    },
    setScan(s) {
      scan = { ...scan, ...s };
      notify(); // индексы файлов/групп не затрагиваются
    },
    subscribe(fn) {
      subs.add(fn);
      return () => subs.delete(fn);
    },
    settings: () => settings,
    version: () => version,
    serverVersion: () => serverVersion,
    loaded: () => loaded,
    scan: () => scan,
    file: (id) => maps.files.get(id),
    group: (id) => maps.groups.get(id),
    tag: (id) => maps.tags.get(id),
    groups: () => [...maps.groups.values()],
    files: () => [...maps.files.values()],
    tags: () => [...maps.tags.values()],
    links: () => [...maps.links.values()],
    unsorted: () => idx().filesByGroup.get(null) || [],
    // Элементы «в пустоте» полотна: без группы, с x,y.
    voidItems: () => idx().voidItems,
    // Источники дерева: из настроек, затем «осиротевшие» корни, у которых остались элементы первого уровня.
    roots() {
      const out = [];
      const seen = new Set();
      for (const p of settings.sources || []) {
        const k = rootKey(p);
        if (!seen.has(k)) {
          seen.add(k);
          out.push({ key: k, path: p });
        }
      }
      const extra = new Map();
      for (const [k, arr] of idx().topBySource) if (!seen.has(k)) extra.set(k, arr[0].source_root);
      for (const [k, p] of [...extra].sort((a, b) => collator.compare(a[1], b[1]))) out.push({ key: k, path: p });
      return out;
    },
    // Дети папки (parentId) или элементы первого уровня источника (parentId null): папки, затем файлы.
    children(parentId, sourceRoot) {
      const c = idx();
      if (parentId === null || parentId === undefined) return c.topBySource.get(rootKey(sourceRoot)) || [];
      return c.byParent.get(parentId) || [];
    },
    // Элемент «разложен»: лежит в группе, или в пустоте полотна, или внутри такой папки.
    isPlaced(id) {
      const c = idx();
      const walk = (fid, depth) => {
        if (c.placed.has(fid)) return c.placed.get(fid);
        const f = maps.files.get(fid);
        let r = false;
        if (f) {
          r = isPlacedSelf(f) || (f.parent_id != null && depth < 200 && walk(f.parent_id, depth + 1));
        }
        c.placed.set(fid, r);
        return r;
      };
      return walk(id, 0);
    },
    // Преобразованная в группу папка не возвращается в дерево, пока в ней нет нераспределённых элементов.
    isConvertedHidden(id) {
      const c = idx();
      if (c.convHidden.has(id)) return c.convHidden.get(id);
      const f = maps.files.get(id);
      const r = !!f && f.converted_group_id != null && !(c.byParent.get(id) || []).some((k) => !isPlacedSelf(k));
      c.convHidden.set(id, r);
      return r;
    },
    // Все нераспределённые элементы на прочитанных уровнях — в порядке дерева, без
    // сортировки (кэшируется до изменения данных). По имени их сортирует опрос (queueIds).
    unsortedVisible() {
      const c = idx();
      const sig = (settings.sources || []).join("|");
      if (c.visible && c.visible.sig === sig) return c.visible.list;
      const list = [];
      const walk = (arr) => {
        for (const f of arr) {
          if (isPlacedSelf(f) || this.isConvertedHidden(f.id)) continue;
          list.push(f);
          if (f.kind === "dir" && f.loaded) walk(c.byParent.get(f.id) || []);
        }
      };
      for (const r of this.roots()) walk(c.topBySource.get(r.key) || []);
      c.visible = { sig, list };
      return list;
    },
    // Сколько их — для счётчиков панели и отладки (дёшево, из того же кэша).
    unsortedVisibleCount() {
      return this.unsortedVisible().length;
    },
    childGroups: (id) => idx().childrenByParent.get(id ?? null) || [],
    groupFiles: (id) => idx().filesByGroup.get(id) || [],
    groupLinks: (id) => idx().linksByContainer.get(id) || [],
    // файлы группы вместе со всеми подгруппами (кэшируется вместе с индексом)
    groupFileCount(id) {
      const c = idx();
      const count = (gid, seen) => {
        if (c.totals.has(gid)) return c.totals.get(gid);
        if (seen.has(gid)) return 0; // защита от цикла
        seen.add(gid);
        let n = (c.filesByGroup.get(gid) || []).length;
        for (const g of c.childrenByParent.get(gid) || []) n += count(g.id, seen);
        c.totals.set(gid, n);
        return n;
      };
      return count(id, new Set());
    },
    groupTags(id) {
      const g = maps.groups.get(id);
      return ((g && g.tags) || []).map((t) => maps.tags.get(t)).filter(Boolean).sort(byName);
    },
    fileTags(id) {
      const f = maps.files.get(id);
      return ((f && f.tags) || []).map((t) => maps.tags.get(t)).filter(Boolean).sort(byName);
    },
    sortedTags: () => [...maps.tags.values()].sort(byName),
    tagUsage: (tagId) => idx().usage.get(tagId) || 0,
    isCollapsed(id) {
      const g = maps.groups.get(id);
      if (!g) return false;
      if (g.collapsed !== null && g.collapsed !== undefined) return g.collapsed;
      return (idx().filesByGroup.get(id) || []).length > AUTO_COLLAPSE;
    },
  };
}
