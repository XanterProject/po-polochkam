// Клиентское состояние: snapshot/patch и селекторы.
const AUTO_COLLAPSE = 50;
const collator = new Intl.Collator("ru", { numeric: true, sensitivity: "base" });
const byName = (a, b) => collator.compare(a.name, b.name);

export function createStore() {
  let settings = {};
  let scan = { running: false, scanned: 0 };
  const maps = { groups: new Map(), files: new Map(), tags: new Map(), links: new Map() };
  const subs = new Set();
  // кэш индексов сбрасывается при любом изменении
  let cache = null;

  const notify = () => {
    for (const fn of [...subs]) fn();
  };
  const changed = () => {
    cache = null;
    notify();
  };
  const idx = () => {
    if (cache) return cache;
    const filesByGroup = new Map();
    const childrenByParent = new Map();
    const usage = new Map();
    const linksByContainer = new Map();
    for (const f of maps.files.values()) {
      const k = f.group_id ?? null;
      if (!filesByGroup.has(k)) filesByGroup.set(k, []);
      filesByGroup.get(k).push(f);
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
    for (const arr of filesByGroup.values()) arr.sort(byName);
    for (const arr of childrenByParent.values()) arr.sort(byName);
    for (const arr of linksByContainer.values()) arr.sort((a, b) => collator.compare(targetName(a), targetName(b)));
    return (cache = { filesByGroup, childrenByParent, usage, linksByContainer });
  };
  const fill = (m, arr) => {
    m.clear();
    for (const x of arr || []) m.set(x.id, x);
  };

  return {
    applySnapshot(s) {
      settings = { ...(s.settings || {}) };
      scan = { ...(s.scan || { running: false, scanned: 0 }) };
      for (const k of Object.keys(maps)) fill(maps[k], s[k]);
      changed();
    },
    applyPatch(p) {
      for (const k of Object.keys(maps)) {
        for (const x of (p.upsert && p.upsert[k]) || []) maps[k].set(x.id, x);
        for (const id of (p.remove && p.remove[k]) || []) maps[k].delete(id);
      }
      if (p.settings) settings = { ...settings, ...p.settings };
      changed();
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
    scan: () => scan,
    file: (id) => maps.files.get(id),
    group: (id) => maps.groups.get(id),
    tag: (id) => maps.tags.get(id),
    groups: () => [...maps.groups.values()],
    files: () => [...maps.files.values()],
    tags: () => [...maps.tags.values()],
    links: () => [...maps.links.values()],
    unsorted: () => idx().filesByGroup.get(null) || [],
    childGroups: (id) => idx().childrenByParent.get(id ?? null) || [],
    groupFiles: (id) => idx().filesByGroup.get(id) || [],
    groupLinks: (id) => idx().linksByContainer.get(id) || [],
    groupTags(id) {
      const g = maps.groups.get(id);
      return ((g && g.tags) || []).map((t) => maps.tags.get(t)).filter(Boolean).sort(byName);
    },
    tagUsage: (tagId) => idx().usage.get(tagId) || 0,
    isCollapsed(id) {
      const g = maps.groups.get(id);
      if (!g) return false;
      if (g.collapsed !== null && g.collapsed !== undefined) return g.collapsed;
      return (idx().filesByGroup.get(id) || []).length > AUTO_COLLAPSE;
    },
  };
}
