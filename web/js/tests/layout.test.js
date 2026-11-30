import { test, assertEq } from "./harness.js";
import { createStore } from "../store.js";
import { layoutGroup, visibleBoxes, CARD_W, CARD_H, GAP, HEADER_H, PAD, COLS } from "../layout.js";

const file = (id, name, group_id = null) => ({
  id, path: "C:\\s\\" + name, source_root: "C:\\s", rel_path: name, name, ext: "", size: 1,
  mtime_ns: 1, group_id, tags: [],
});
const group = (id, name, parent_id = null, extra = {}) => ({
  id, parent_id, name, kind: "user", x: 0, y: 0, color: null, collapsed: null, tags: [], ...extra,
});
const mkStore = (o) => {
  const s = createStore();
  s.applySnapshot({ settings: {}, groups: [], files: [], tags: [], links: [], ...o });
  return s;
};

test("layout constants", () => {
  assertEq([CARD_W, CARD_H, GAP, HEADER_H, PAD, COLS], [200, 26, 6, 34, 10, 3]);
});

test("layout collapsed group is header only", () => {
  const s = mkStore({
    groups: [group(1, "G", null, { collapsed: true, x: 40, y: 50 }), group(2, "Sub", 1)],
    files: [file(1, "a", 1), file(2, "b", 1)],
  });
  const b = layoutGroup(1, s);
  assertEq([b.id, b.kind, b.x, b.y, b.h, b.children.length], [1, "group", 40, 50, HEADER_H, 0]);
  assertEq(b.w, COLS * CARD_W + (COLS - 1) * GAP + 2 * PAD);
});

test("layout orders subgroups, links, files alphabetically", () => {
  const s = mkStore({
    groups: [group(1, "G"), group(2, "яблоко", 1), group(3, "Арбуз", 1), group(4, "Цель2"), group(5, "Цель10")],
    links: [{ id: 1, target_group_id: 5, container_group_id: 1 }, { id: 2, target_group_id: 4, container_group_id: 1 }],
    files: [file(1, "файл10", 1), file(2, "файл2", 1), file(3, "Б", 1), file(4, "x", 4)],
  });
  const b = layoutGroup(1, s);
  const desc = b.children.map((c) => c.kind + ":" + c.id);
  assertEq(desc, ["group:3", "group:2", "link:2", "link:1", "file:3", "file:2", "file:1"]);
  // файлы — сеткой по COLS, первая карточка под шапкой
  const f = b.children.filter((c) => c.kind === "file");
  assertEq([f[0].w, f[0].h], [CARD_W, CARD_H]);
  assertEq(f[1].x - f[0].x, CARD_W + GAP);
  assertEq(f[0].y, f[1].y);
  // подгруппы — внутри рамки родителя, друг под другом
  const [g3, g2] = b.children;
  assertEq(g3.x, b.x + PAD);
  assertEq(g3.y, b.y + HEADER_H + PAD);
  assertEq(g2.y, g3.y + g3.h + GAP);
  const last = b.children[b.children.length - 1];
  assertEq(b.y + b.h, last.y + last.h + PAD);
});

test("visibleBoxes culls outside", () => {
  const s = mkStore({
    groups: [group(1, "A", null, { x: 0, y: 0 }), group(2, "B", null, { x: 5000, y: 5000 })],
    files: Array.from({ length: 30 }, (_, i) => file(i + 1, "f" + String(i).padStart(2, "0"), 1)),
  });
  const roots = [layoutGroup(1, s), layoutGroup(2, s)];
  const vis = visibleBoxes(roots, { x: 0, y: 0, w: 640, h: HEADER_H + PAD + CARD_H + 1 });
  const keys = vis.map((b) => b.kind + ":" + b.id);
  assertEq(keys.includes("group:2"), false);
  assertEq(keys.includes("group:1"), true);
  assertEq(keys.filter((k) => k.startsWith("file:")).length, 3); // только первая строка
  assertEq(visibleBoxes(roots, { x: -900, y: -900, w: 100, h: 100 }).length, 0);
});

test("visibleBoxes maxDepth 0 returns roots only", () => {
  const s = mkStore({ groups: [group(1, "A"), group(2, "S", 1)], files: [file(1, "a", 1), file(2, "b", 2)] });
  const roots = [layoutGroup(1, s)];
  const all = visibleBoxes(roots, { x: 0, y: 0, w: 2000, h: 2000 });
  assertEq(all.length, 4);
  assertEq(visibleBoxes(roots, { x: 0, y: 0, w: 2000, h: 2000 }, 0).map((b) => b.kind + ":" + b.id), ["group:1"]);
});
