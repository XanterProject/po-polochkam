import { test, assertEq } from "./harness.js";
import { createStore } from "../store.js";
import { suggest, resolve, middleEllipsis, queueIds, itemTitle } from "../quizmatch.js";

const g = (id, name, tags = [], parent_id = null, kind = "user") => ({
  id, parent_id, name, kind, x: 0, y: 0, color: null, collapsed: null, tags,
});

function mk(tags, groups) {
  const s = createStore();
  s.applySnapshot({ settings: {}, groups, files: [], tags, links: [], scan: { running: false, scanned: 0 } });
  return s;
}
const T = (id, name) => ({ id, name });

test("quizmatch resolve: one group -> single", () => {
  const s = mk([T(1, "Счета")], [g(1, "Бухгалтерия", [1]), g(2, "Архив")]);
  const r = resolve("Счета", s);
  assertEq(r.mode, "single");
  assertEq(r.tag.id, 1);
  assertEq(r.groups.map((x) => x.id), [1]);
});

test("quizmatch resolve: two groups -> choose, only those, by path", () => {
  const s = mk([T(1, "Дубль")], [g(1, "Я", [1]), g(2, "Б", [1]), g(3, "Другая")]);
  const r = resolve("Дубль", s);
  assertEq(r.mode, "choose");
  assertEq(r.groups.map((x) => x.id), [2, 1]);
});

test("quizmatch resolve: unknown input -> all user groups by full path, trash excluded", () => {
  const s = mk([T(1, "Т")], [g(1, "Ящик"), g(2, "Бета", [], 1), g(3, "!УДАЛЕНИЕ!", [], null, "trash"), g(4, "Альфа")]);
  const r = resolve("нет такого", s);
  assertEq(r.mode, "all");
  assertEq(r.tag, null);
  assertEq(r.groups.map((x) => x.id), [4, 1, 2]); // Альфа, Ящик, Ящик / Бета
});

test("quizmatch resolve: tag without groups -> all, tag returned", () => {
  const s = mk([T(1, "Пустой")], [g(1, "А"), g(2, "Б")]);
  const r = resolve("Пустой", s);
  assertEq(r.mode, "all");
  assertEq(r.tag.id, 1);
  assertEq(r.groups.length, 2);
});

test("quizmatch resolve: case and spaces ignored; trash with tag not counted", () => {
  const s = mk([T(1, "Счета")], [g(1, "А", [1]), g(2, "!УДАЛЕНИЕ!", [1], null, "trash")]);
  const r = resolve("  сЧЕТА ", s);
  assertEq(r.mode, "single");
  assertEq(r.groups.map((x) => x.id), [1]);
});

test("quizmatch suggest: prefix, case-insensitive, up to 8", () => {
  const tags = [T(1, "Договор"), T(2, "договоры 2"), T(3, "Дело"), T(4, "Акт")];
  assertEq(suggest("до", tags).map((t) => t.id), [1, 2]);
  assertEq(suggest("  ДЕ", tags).map((t) => t.id), [3]);
  assertEq(suggest("", tags), []);
  const many = Array.from({ length: 12 }, (_, i) => T(i + 1, "Тег " + String(i).padStart(2, "0")));
  assertEq(suggest("тег", many).length, 8);
  assertEq(suggest("тег", many).map((t) => t.name)[0], "Тег 00");
});

test("quizmatch middleEllipsis: keeps both ends, fits limit", () => {
  const fits = (s) => s.length <= 11;
  assertEq(middleEllipsis("short", fits), "short");
  const r = middleEllipsis("0123456789abcdefghij", fits);
  assertEq(r.length <= 11, true);
  assertEq(r.includes("…"), true);
  assertEq(r.startsWith("0123"), true);
  assertEq(r.endsWith("ghij"), true);
});

test("quizmatch queueIds: alphabetical ru-numeric, folders included, input untouched", () => {
  const items = [
    { id: 1, name: "файл10", kind: "file" },
    { id: 2, name: "Папка", kind: "dir" },
    { id: 3, name: "файл2", kind: "file" },
    { id: 4, name: "Альфа", kind: "file" },
  ];
  assertEq(queueIds(items), [4, 2, 3, 1]);
  assertEq(items.map((x) => x.id), [1, 2, 3, 4]);
});

test("quizmatch itemTitle: folder gets the folder mark", () => {
  assertEq(itemTitle({ name: "Папка", kind: "dir" }), "📁 Папка");
  assertEq(itemTitle({ name: "a.pdf", kind: "file" }), "a.pdf");
});

test("quizmatch: queue and title use the display name; renamed gets ✎", () => {
  const items = [
    { id: 1, name: "б.txt", new_name: null, kind: "file" },
    { id: 2, name: "я.txt", new_name: "а.txt", kind: "file" },
  ];
  assertEq(queueIds(items), [2, 1]);
  assertEq(itemTitle(items[1]), "а.txt ✎");
  assertEq(itemTitle({ name: "П", new_name: "Новая", kind: "dir" }), "📁 Новая ✎");
  assertEq(itemTitle(items[0]), "б.txt");
});
