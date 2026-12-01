import { test, assertEq } from "./harness.js";
import { createStore } from "../store.js";
import { layoutGroup, layoutVoid, groupCols, visibleBoxes, CARD_W, CARD_H, GAP, HEADER_H, PAD, COLS, GROUP_W, MIN_GROUP_W, MIN_GROUP_H } from "../layout.js";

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

test("groupCols from width", () => {
  assertEq([groupCols(GROUP_W), groupCols(MIN_GROUP_W), groupCols(100), groupCols(426), groupCols(425), groupCols(2000)],
    [3, 1, 1, 2, 1, 9]);
  assertEq([MIN_GROUP_W, MIN_GROUP_H], [220, 120]);
});

test("layout uses group.w for columns, cards keep CARD_W", () => {
  const s = mkStore({
    groups: [group(1, "G", null, { w: 426 })],
    files: Array.from({ length: 5 }, (_, i) => file(i + 1, "f" + i, 1)),
  });
  const b = layoutGroup(1, s);
  assertEq(b.w, 426);
  const f = b.children;
  assertEq(f.map((c) => c.w), [CARD_W, CARD_W, CARD_W, CARD_W, CARD_W]);
  assertEq([f[0].y === f[1].y, f[2].y > f[1].y, f[2].x], [true, true, b.x + PAD]); // 2 колонки
  assertEq(b.h, HEADER_H + PAD + 3 * (CARD_H + GAP) - GAP + PAD);
});

test("layout height is max(group.h, content); collapsed ignores h", () => {
  const s = mkStore({
    groups: [group(1, "A", null, { h: 500 }), group(2, "B", null, { h: 130 }), group(3, "C", null, { h: 500, collapsed: true })],
    files: Array.from({ length: 30 }, (_, i) => file(i + 1, "f" + i, 2)),
  });
  assertEq(layoutGroup(1, s).h, 500);
  assertEq(layoutGroup(2, s).h, HEADER_H + PAD + 10 * (CARD_H + GAP) - GAP + PAD);
  assertEq(layoutGroup(3, s).h, HEADER_H);
});

test("layout subgroup widths: default fills parent, explicit widens parent", () => {
  const s = mkStore({
    groups: [group(1, "P"), group(2, "Узкая", 1), group(3, "Широкая", 1, { w: 900 }), group(4, "Q"), group(5, "S", 4, { w: 300 })],
    files: Array.from({ length: 6 }, (_, i) => file(i + 1, "f" + i, 2)),
  });
  const b = layoutGroup(1, s);
  assertEq(b.w, 900 + 2 * PAD);
  const [narrow, wide] = b.children; // по имени: «Узкая», «Широкая»
  assertEq([narrow.id, narrow.w, wide.id, wide.w], [2, 900, 3, 900]);
  assertEq(narrow.children.filter((c) => c.kind === "file").length, 6);
  assertEq(narrow.children[3].y, narrow.children[0].y); // 4 колонки в 900
  const q = layoutGroup(4, s);
  assertEq([q.w, q.children[0].w], [GROUP_W, 300]); // подгруппа уже родителя — слева
});

test("layout sizeOf override takes precedence", () => {
  const s = mkStore({ groups: [group(1, "G", null, { w: 900 }), group(2, "S", 1)] });
  const b = layoutGroup(1, s, null, (g) => (g.id === 1 ? { w: 300, h: 400 } : g));
  assertEq([b.w, b.h], [300, 400]);
});

test("layoutVoid places void items at x,y", () => {
  const s = mkStore({
    files: [file(1, "a"), { ...file(2, "b"), x: 100, y: 50 }, { ...file(3, "c", 7), x: 5, y: 5 }, { ...file(4, "d"), kind: "dir", x: -10, y: 0 }],
  });
  const v = layoutVoid(s);
  assertEq(v.map((b) => [b.kind, b.id, b.x, b.y, b.w, b.h]),
    [["file", 2, 100, 50, CARD_W, CARD_H], ["file", 4, -10, 0, CARD_W, CARD_H]]);
});
