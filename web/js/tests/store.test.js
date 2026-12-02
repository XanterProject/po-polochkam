import { test, assertEq } from "./harness.js";
import { createStore } from "../store.js";
import { queueIds } from "../quizmatch.js";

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

// ---------- дерево ----------
const SRC = "C:\\s";
const item = (id, name, parent_id = null, extra = {}) => ({
  id, path: SRC + "\\" + name, source_root: SRC, rel_path: name, name, ext: "", size: 1, mtime_ns: 1,
  group_id: null, tags: [], kind: "file", parent_id, loaded: false, x: null, y: null, ...extra,
});
const dir = (id, name, parent_id = null, extra = {}) => item(id, name, parent_id, { kind: "dir", ...extra });
const treeSnap = (files, sources = [SRC]) => snap({ settings: { sources }, files });

test("children: folders first, then files, ru numeric collation", () => {
  const s = createStore();
  s.applySnapshot(treeSnap([item(1, "б10"), item(2, "б2"), dir(3, "Яя"), dir(4, "Аа"), item(5, "а1"), item(6, "x", 3)]));
  assertEq(s.children(null, SRC).map((f) => f.id), [4, 3, 5, 2, 1]);
  assertEq(s.children(3).map((f) => f.id), [6]);
  assertEq(s.children(4), []);
  // ключ источника не зависит от регистра и косой черты
  assertEq(s.children(null, "c:/S/").length, 5);
});

test("isPlaced: group, x/y, placed ancestor", () => {
  const s = createStore();
  s.applySnapshot(snap({
    groups: [group(1, "G")],
    settings: { sources: [SRC] },
    files: [
      item(1, "free"), item(2, "ing", null, { group_id: 1 }), item(3, "air", null, { x: 5, y: 7 }),
      dir(4, "D", null, { group_id: 1, loaded: true }), item(5, "in-d", 4), dir(6, "D2", 4, { loaded: true }), item(7, "deep", 6),
      dir(8, "free-dir", null, { loaded: true }), item(9, "child", 8),
    ],
  }));
  const placed = [1, 2, 3, 4, 5, 6, 7, 8, 9].filter((id) => s.isPlaced(id));
  assertEq(placed, [2, 3, 4, 5, 6, 7]);
  assertEq(s.isPlaced(999), false);
  // перемещение предка отражается после патча
  s.applyPatch({ upsert: { files: [{ ...s.file(8), x: 1, y: 1 }] } });
  assertEq(s.isPlaced(9), true);
});

test("unsortedVisible: loaded levels only, placed hidden, survivors under their source", () => {
  const s = createStore();
  s.applySnapshot(treeSnap([
    dir(1, "Открытая", null, { loaded: true }), item(2, "в-открытой", 1),
    dir(3, "Закрытая", null, { loaded: false }), item(4, "не-прочитан", 3),
    dir(5, "Разложена", null, { loaded: true, group_id: 9 }), item(6, "внутри", 5),
    item(7, "вылет", null, { rel_path: "Пропавшая\\вылет" }), item(8, "в-пустоте", null, { x: 1, y: 2 }),
  ]));
  // без сортировки на каждой пересборке: порядок — как в дереве; по имени сортирует опрос (queueIds)
  assertEq(s.unsortedVisible().map((f) => f.name).sort(), ["в-открытой", "вылет", "Закрытая", "Открытая"].sort());
  assertEq(queueIds(s.unsortedVisible()).map((id) => s.file(id).name), ["в-открытой", "вылет", "Закрытая", "Открытая"]);
  assertEq(s.unsortedVisibleCount(), 4);
});

test("unsortedVisible: tree order, no name sort on rebuild", () => {
  const s = createStore();
  s.applySnapshot(treeSnap([dir(1, "Я-папка", null, { loaded: true }), item(2, "а-внутри", 1), item(3, "б-файл")]));
  // папка, её содержимое, затем файлы уровня — без пересортировки по имени
  assertEq(s.unsortedVisible().map((f) => f.id), [1, 2, 3]);
  assertEq(s.unsortedVisibleCount(), 3);
});

test("roots: settings sources first, then orphan source roots with items", () => {
  const s = createStore();
  const other = item(1, "z", null, { source_root: "D:\\old", path: "D:\\old\\z" });
  s.applySnapshot(treeSnap([other, item(2, "a")], [SRC, "E:\\empty"]));
  assertEq(s.roots().map((r) => r.path), [SRC, "E:\\empty", "D:\\old"]);
  assertEq(s.children(null, "D:\\old").map((f) => f.id), [1]);
});

test("voidItems: no group, x and y set", () => {
  const s = createStore();
  s.applySnapshot(snap({
    files: [file(1, "a"), file(2, "b", null, { x: 10, y: 20 }), file(3, "c", 5, { x: 1, y: 1 }), file(4, "d", null, { x: 0, y: null })],
  }));
  assertEq(s.voidItems().map((f) => f.id), [2]);
  s.applyPatch({ upsert: { files: [file(1, "a", null, { x: 0, y: 0 })] } });
  assertEq(s.voidItems().map((f) => f.id).sort(), [1, 2]);
});

test("display names: group files and tree children sort by new_name ?? name", () => {
  const s = createStore();
  s.applySnapshot(treeSnap([
    item(1, "б.txt", null, { group_id: 9 }), item(2, "в.txt", null, { group_id: 9, new_name: "а.txt" }),
    item(3, "я.txt"), item(4, "ю.txt", null, { new_name: "аа.txt" }),
  ]));
  assertEq(s.groupFiles(9).map((f) => f.id), [2, 1]);
  assertEq(s.children(null, SRC).map((f) => f.id), [2, 4, 1, 3]); // «а», «аа», «б», «я»
});

test("converted folder: hidden from unsortedVisible unless it has unplaced children", () => {
  const s = createStore();
  s.applySnapshot(treeSnap([
    dir(1, "Преобразована", null, { loaded: true, converted_group_id: 5 }), item(2, "в-группе", 1, { group_id: 5 }),
    dir(3, "Обычная", null, { loaded: true }),
  ]));
  assertEq(s.isConvertedHidden(1), true);
  assertEq(s.isConvertedHidden(3), false);
  assertEq(s.unsortedVisible().map((f) => f.id), [3]);
  // в ней появился новый нераспределённый элемент — снова видна как обычная папка
  s.applyPatch({ upsert: { files: [item(4, "новый", 1)] } });
  assertEq(s.isConvertedHidden(1), false);
  assertEq(s.unsortedVisible().map((f) => f.id).sort(), [1, 3, 4]);
});
