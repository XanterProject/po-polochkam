import { test, assertEq } from "./harness.js";
import { createStore } from "../store.js";
import { suggest, resolve, middleEllipsis, queueIds, itemTitle, parseChain, resolveChain, replaceLast } from "../quizmatch.js";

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

// ---------- цепочки тегов ----------
test("quizmatch parseChain: commas, trim, empty segments dropped", () => {
  assertEq(parseChain(" Лицензии ,эдиус, "), ["Лицензии", "эдиус"]);
  assertEq(parseChain("Один"), ["Один"]);
  assertEq(parseChain(" , ,"), []);
});

test("quizmatch suggest: works on the last segment; replaceLast keeps the head", () => {
  const tags = [T(1, "Лицензии"), T(2, "Эдиус")];
  assertEq(suggest("Лицензии, эд", tags).map((t) => t.id), [2]);
  assertEq(suggest("Лицензии, ", tags), []);
  assertEq(replaceLast("Лицензии, эд", "Эдиус"), "Лицензии, Эдиус");
  assertEq(replaceLast("ли", "Лицензии"), "Лицензии");
});

// Лицензии(тег Л) > Эдиус(тег Э); Софт(тег Э) отдельно
function chainStore(extraGroups = [], extraTags = []) {
  return mk(
    [T(1, "Лицензии"), T(2, "Эдиус"), ...extraTags],
    [g(1, "Лицензии", [1]), g(2, "Эдиус", [2], 1), g(3, "Софт", [2]), ...extraGroups],
  );
}

test("quizmatch resolveChain: tags are not inherited — Лицензии, Эдиус -> single", () => {
  const r = resolveChain(["Лицензии", "Эдиус"], chainStore());
  assertEq(r.mode, "single");
  assertEq(r.groups.map((x) => x.id), [2]);
  assertEq(r.tag.id, 2);
});

test("quizmatch resolveChain: case-insensitive; intermediate untagged group allowed", () => {
  const s = mk(
    [T(1, "Лицензии"), T(2, "Эдиус")],
    [g(1, "Лицензии", [1]), g(4, "Промежуточная", [], 1), g(2, "Эдиус", [2], 4), g(3, "Софт", [2])],
  );
  const r = resolveChain(["лицензии", "ЭДИУС"], s);
  assertEq(r.mode, "single");
  assertEq(r.groups.map((x) => x.id), [2]);
});

test("quizmatch resolveChain: group matches if the tag is one of its tags", () => {
  const s = mk([T(1, "Лицензии"), T(2, "Эдиус"), T(3, "Видео")], [g(1, "Лицензии", [3, 1]), g(2, "Эдиус", [3, 2], 1)]);
  assertEq(resolveChain(["Лицензии", "Эдиус"], s).groups.map((x) => x.id), [2]);
});

test("quizmatch resolveChain: two matching -> choose, only those", () => {
  const s = chainStore([g(4, "Старые", [2], 1)]);
  const r = resolveChain(["Лицензии", "Эдиус"], s);
  assertEq(r.mode, "choose");
  assertEq(r.groups.map((x) => x.id), [4, 2]); // по полному пути: Лицензии / Старые, Лицензии / Эдиус
});

test("quizmatch resolveChain: Эдиус exists but not under Лицензии -> create in Лицензии", () => {
  const s = mk([T(1, "Лицензии"), T(2, "Эдиус")], [g(1, "Лицензии", [1]), g(3, "Софт", [2])]);
  const r = resolveChain(["Лицензии", "Эдиус"], s);
  assertEq(r.mode, "create");
  assertEq(r.groups, []);
  assertEq(r.create.parents.map((x) => x.id), [1]);
  assertEq(r.create.missing, ["Эдиус"]);
});

test("quizmatch resolveChain: deepest existing part; missing tail of several levels", () => {
  const r = resolveChain(["Лицензии", "Эдиус", "2024", "Ключи"], chainStore([], [T(9, "2024")]));
  assertEq(r.mode, "create");
  assertEq(r.create.parents.map((x) => x.id), [2]);
  assertEq(r.create.missing, ["2024", "Ключи"]);
});

test("quizmatch resolveChain: nothing exists -> top level, all missing; case ignored", () => {
  const r = resolveChain(["нет", "совсем"], chainStore());
  assertEq(r.mode, "create");
  assertEq(r.create.parents, []);
  assertEq(r.create.missing, ["нет", "совсем"]);
  const r2 = resolveChain(["эдиус", "лицензии"], chainStore()); // порядок важен: Лицензии не внутри Эдиус
  assertEq(r2.mode, "create");
  assertEq(r2.create.parents.map((x) => x.id).sort(), [2, 3]);
  assertEq(r2.create.missing, ["лицензии"]);
});

test("quizmatch resolveChain: trash ignored; one segment -> same as resolve", () => {
  const s = chainStore([g(8, "!УДАЛЕНИЕ!", [1], null, "trash")]);
  const r = resolveChain(["Эдиус"], s);
  assertEq(r.mode, "choose");
  assertEq(r.groups.map((x) => x.id), [2, 3]);
  assertEq(resolveChain(["Лицензии"], s).groups.map((x) => x.id), [1]);
});
