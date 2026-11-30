import { test, assertEq } from "./harness.js";
import { createStore } from "../store.js";

const file = (id, name, group_id = null, extra = {}) => ({
  id, path: "C:\\s\\" + name, source_root: "C:\\s", rel_path: name, name, ext: "", size: 1,
  mtime_ns: 1, group_id, tags: [], ...extra,
});
const group = (id, name, parent_id = null, extra = {}) => ({
  id, parent_id, name, kind: "user", x: 0, y: 0, color: null, collapsed: null, tags: [], ...extra,
});
const snap = (o = {}) => ({
  settings: { theme: "dark" }, groups: [], files: [], tags: [], links: [],
  scan: { running: false, scanned: 0 }, ...o,
});

test("unsorted sorted ru numeric", () => {
  const s = createStore();
  s.applySnapshot(snap({ files: [file(1, "файл10"), file(2, "файл2"), file(3, "Альфа"), file(4, "x", 9)] }));
  assertEq(s.unsorted().map((f) => f.name), ["Альфа", "файл2", "файл10"]);
});

test("patch upsert and remove", () => {
  const s = createStore();
  s.applySnapshot(snap({ files: [file(1, "a"), file(2, "b")], groups: [group(1, "G")] }));
  let calls = 0;
  s.subscribe(() => calls++);
  s.applyPatch({ upsert: { files: [file(1, "a", 1), file(3, "c")] }, remove: { files: [2] } });
  assertEq(s.file(1).group_id, 1);
  assertEq(s.file(2), undefined);
  assertEq(s.file(3).name, "c");
  assertEq(s.groupFiles(1).map((f) => f.id), [1]);
  assertEq(s.unsorted().map((f) => f.id), [3]);
  s.applyPatch({ upsert: {}, remove: { groups: [1] }, settings: { theme: "light" } });
  assertEq(s.group(1), undefined);
  assertEq(s.settings().theme, "light");
  assertEq(calls, 2);
});

test("auto collapse over 50", () => {
  const s = createStore();
  const mk = (n) => Array.from({ length: n }, (_, i) => file(i + 1, "f" + i, 1));
  s.applySnapshot(snap({ groups: [group(1, "G")], files: mk(51) }));
  assertEq(s.isCollapsed(1), true);
  s.applySnapshot(snap({ groups: [group(1, "G")], files: mk(50) }));
  assertEq(s.isCollapsed(1), false);
  s.applySnapshot(snap({ groups: [group(1, "G", null, { collapsed: false })], files: mk(51) }));
  assertEq(s.isCollapsed(1), false);
  s.applySnapshot(snap({ groups: [group(1, "G", null, { collapsed: true })], files: mk(1) }));
  assertEq(s.isCollapsed(1), true);
});

test("tagUsage counts groups", () => {
  const s = createStore();
  s.applySnapshot(snap({
    tags: [{ id: 1, name: "t" }, { id: 2, name: "u" }],
    groups: [group(1, "B", null, { tags: [1] }), group(2, "A", null, { tags: [1, 2] }), group(3, "C", 1)],
    files: [file(1, "x", 1, { tags: [1] })],
  }));
  assertEq(s.tagUsage(1), 2);
  assertEq(s.tagUsage(2), 1);
  assertEq(s.groupTags(2).map((t) => t.name), ["t", "u"]);
  assertEq(s.childGroups(null).map((g) => g.name), ["A", "B"]);
  assertEq(s.childGroups(1).map((g) => g.name), ["C"]);
});

test("groupLinks sorted by target name", () => {
  const s = createStore();
  s.applySnapshot(snap({
    groups: [group(1, "G"), group(2, "Цель10"), group(3, "цель2")],
    links: [{ id: 1, target_group_id: 2, container_group_id: 1 }, { id: 2, target_group_id: 3, container_group_id: 1 },
      { id: 3, target_group_id: 1, container_group_id: 2 }],
  }));
  assertEq(s.groupLinks(1).map((l) => l.id), [2, 1]);
  assertEq(s.groupLinks(2).map((l) => l.id), [3]);
  assertEq(s.groupLinks(3), []);
});

test("groupFileCount is recursive", () => {
  const s = createStore();
  s.applySnapshot(snap({
    groups: [group(1, "G"), group(2, "S", 1), group(3, "SS", 2), group(4, "Other")],
    files: [file(1, "a", 1), file(2, "b", 2), file(3, "c", 3), file(4, "d", 3), file(5, "e", 4), file(6, "u")],
  }));
  assertEq([s.groupFileCount(1), s.groupFileCount(2), s.groupFileCount(3), s.groupFileCount(4)], [4, 3, 2, 1]);
  s.applyPatch({ upsert: { files: [file(6, "u", 3)] } });
  assertEq(s.groupFileCount(1), 5);
});

test("version bumps only on data changes; loaded after snapshot", () => {
  const s = createStore();
  assertEq(s.loaded(), false);
  s.applySnapshot(snap({ groups: [group(1, "G")] }));
  assertEq(s.loaded(), true);
  const v = s.version();
  s.setScan({ running: true, scanned: 5 });
  s.applyPatch({ settings: { camera: { x: 1, y: 2, zoom: 1 } } });
  assertEq(s.version(), v);
  s.applyPatch({ upsert: { groups: [group(1, "H")] } });
  assertEq(s.version(), v + 1);
});

test("tagUsage zero after detach", () => {
  const s = createStore();
  s.applySnapshot(snap({
    groups: [group(1, "G", null, { tags: [1] })],
    tags: [{ id: 1, name: "t" }],
  }));
  assertEq(s.tagUsage(1), 1);
  s.applyPatch({ upsert: { groups: [group(1, "G", null, { tags: [] })] } });
  assertEq(s.tagUsage(1), 0);
});

test("sortedTags and fileTags use ru collator", () => {
  const s = createStore();
  s.applySnapshot(snap({
    files: [file(1, "a", null, { tags: [3, 1, 99] })],
    tags: [{ id: 1, name: "яблоко" }, { id: 2, name: "Арбуз" }, { id: 3, name: "тег10" }, { id: 4, name: "тег2" }],
  }));
  assertEq(s.sortedTags().map((t) => t.name), ["Арбуз", "тег2", "тег10", "яблоко"]);
  assertEq(s.fileTags(1).map((t) => t.name), ["тег10", "яблоко"]);
  assertEq(s.fileTags(5), []);
});
