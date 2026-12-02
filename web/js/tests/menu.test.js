import { test, assertEq } from "./harness.js";
import { menuFor, openMenu, closeMenu } from "../menu.js";
import * as modal from "../modal.js";

const store = (collapsedIds = []) => ({
  isCollapsed: (id) => collapsedIds.includes(id),
  group: (id) => ({ id, kind: "user" }),
});
const summary = (items) => items.map((i) => `${i.hotkey}:${i.label}${i.disabled ? ":off" : ""}`);

test("file menu: digits and labels", () => {
  const items = menuFor("file", { id: 1 }, store(), { count: 1 });
  assertEq(summary(items), [
    "1:Открыть файл", "2:Открыть путь", "3:Свойства", "4:Сбросить в нераспределённое", "5:Удалить", "6:Переименовать",
    "7:Копировать путь",
  ]);
  assertEq(items[5].id, "renameItem");
});

test("multi-file menu: only 4, 5, 7 active (rename needs one item)", () => {
  const items = menuFor("file", { id: 1 }, store(), { count: 3 });
  assertEq(items.map((i) => !!i.disabled), [true, true, true, false, false, true, false]);
});

test("dir menu: tree-visible folder has «Показать в дереве», digits follow the list", () => {
  const items = menuFor("dir", { id: 1, kind: "dir" }, store(), { count: 1, treeVisible: true });
  assertEq(summary(items), [
    "1:Показать в дереве", "2:Свойства", "3:Сбросить в нераспределённое", "4:Удалить (в !УДАЛЕНИЕ!)", "5:Переименовать",
    "6:Копировать путь",
  ]);
  assertEq(items.map((i) => i.id), ["showInTree", "properties", "unassign", "trash", "renameItem", "copyPath"]);
});

test("dir menu: folder in a group or in the void has no «Показать в дереве»; digits renumber", () => {
  const items = menuFor("dir", { id: 1, kind: "dir" }, store(), { count: 1, treeVisible: false });
  assertEq(summary(items), [
    "1:Свойства", "2:Сбросить в нераспределённое", "3:Удалить (в !УДАЛЕНИЕ!)", "4:Переименовать", "5:Копировать путь"]);
});

test("dir menu: «Преобразовать в группу» only with ctx.canConvert, before «Копировать путь»", () => {
  const items = menuFor("dir", { id: 1, kind: "dir" }, store(), { count: 1, canConvert: true });
  assertEq(summary(items), [
    "1:Свойства", "2:Сбросить в нераспределённое", "3:Удалить (в !УДАЛЕНИЕ!)", "4:Переименовать",
    "5:Преобразовать в группу", "6:Копировать путь"]);
  assertEq(items[4].id, "convert");
  const calls = [];
  menuFor("dir", { id: 2 }, store(), { count: 1, canConvert: true, act: (n, e) => calls.push([n, e.id]) })[4].action();
  assertEq(calls, [["convert", 2]]);
});

test("dir menu: multi-selection disables tree and properties like the file menu", () => {
  const items = menuFor("dir", { id: 1, kind: "dir" }, store(), { count: 3, treeVisible: true });
  assertEq(items.map((i) => !!i.disabled), [true, true, false, false, true, false]);
  const calls = [];
  const f = menuFor("dir", { id: 4 }, store(), { count: 1, treeVisible: true, act: (n, e) => calls.push([n, e.id]) });
  f[0].action();
  f[1].action();
  assertEq(calls, [["showInTree", 4], ["properties", 4]]);
});

test("group menu: digits and labels, collapse toggle", () => {
  const g = { id: 5, kind: "user", name: "Г" };
  assertEq(summary(menuFor("group", g, store(), {})), [
    "1:Новая подгруппа", "2:Переименовать", "3:Цвет", "4:Создать ярлык", "5:Расформировать…", "6:Свернуть",
  ]);
  assertEq(menuFor("group", g, store([5]), {})[5].label, "Развернуть");
});

test("trash group menu: only item 6 active", () => {
  const items = menuFor("group", { id: 9, kind: "trash", name: "!УДАЛЕНИЕ!" }, store(), {});
  assertEq(items.map((i) => !!i.disabled), [true, true, true, true, true, false]);
});

test("link menu", () => {
  assertEq(summary(menuFor("link", { id: 3, target_group_id: 1 }, store(), {})), ["1:Перейти к оригиналу", "2:Удалить ярлык"]);
});

test("item actions call ctx.act with item id and entity", () => {
  const calls = [];
  const f = { id: 7 };
  const items = menuFor("file", f, store(), { count: 1, act: (name, ent) => calls.push([name, ent.id]) });
  items[0].action();
  items[5].action();
  items[6].action();
  assertEq(calls, [["openFile", 7], ["renameItem", 7], ["copyPath", 7]]);
});

const key = (k) => document.dispatchEvent(new KeyboardEvent("keydown", { key: k, bubbles: true, cancelable: true }));

test("openMenu: digit runs item, Esc closes, disabled digit ignored", () => {
  const ran = [];
  const items = [
    { label: "A", hotkey: 1, action: () => ran.push("A") },
    { label: "B", hotkey: 2, disabled: true, action: () => ran.push("B") },
    { label: "C", hotkey: 3, action: () => ran.push("C") },
  ];
  openMenu({ x: 10, y: 10 }, items);
  assertEq(document.querySelectorAll(".ctx-menu").length, 1);
  assertEq(document.querySelectorAll(".ctx-menu .hk").length, 3);
  key("2");
  assertEq(ran, []);
  assertEq(document.querySelectorAll(".ctx-menu").length, 1);
  key("3");
  assertEq(ran, ["C"]);
  assertEq(document.querySelectorAll(".ctx-menu").length, 0);
  openMenu({ x: 10, y: 10 }, items);
  key("Escape");
  assertEq(document.querySelectorAll(".ctx-menu").length, 0);
  closeMenu();
});

test("openMenu: arrows + Enter, stays in viewport", () => {
  const ran = [];
  openMenu({ x: 99999, y: 99999 }, [
    { label: "A", hotkey: 1, disabled: true, action: () => ran.push("A") },
    { label: "B", hotkey: 2, action: () => ran.push("B") },
    { label: "C", hotkey: 3, action: () => ran.push("C") },
  ]);
  const r = document.querySelector(".ctx-menu").getBoundingClientRect();
  assertEq(r.right <= innerWidth + 0.5 && r.bottom <= innerHeight + 0.5 && r.left >= 0 && r.top >= 0, true);
  key("ArrowDown");
  key("ArrowDown");
  key("Enter");
  assertEq(ran, ["C"]);
});

// закрывающиеся окна ещё в DOM на время анимации — берём самое новое
const last = (sel) => [...document.querySelectorAll(sel)].pop();
const lastAll = (sel) => { const m = [...document.querySelectorAll(".modal")].pop(); return m.querySelectorAll(sel); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

test("modal.confirm resolves true on Enter, false on Esc, text keeps line breaks", async () => {
  let p = modal.confirm("a\nb", { danger: true });
  assertEq(last(".modal-text").textContent, "a\nb");
  assertEq(last(".modal-ok").classList.contains("danger"), true);
  assertEq(document.activeElement, last(".modal-cancel")); // опасное: фокус на «Отмена»
  last(".modal-ok").click();
  assertEq(await p, true);
  p = modal.confirm("plain");
  key("Enter");
  assertEq(await p, true);
  p = modal.confirm("x");
  key("Escape");
  assertEq(await p, false);
  p = modal.confirm("x");
  last(".modal-cancel").click();
  assertEq(await p, false);
  await sleep(300);
  assertEq(document.querySelectorAll(".modal").length, 0);
});

test("modal.prompt: select option preselects a range", async () => {
  const p = modal.prompt("Имя:", "a.b.txt", { select: [0, 3] });
  await sleep(20);
  const input = last(".modal-input");
  assertEq([input.selectionStart, input.selectionEnd], [0, 3]);
  key("Escape");
  assertEq(await p, null);
});

test("modal.prompt resolves typed value or null", async () => {
  let p = modal.prompt("Имя:", "old");
  const input = last(".modal-input");
  assertEq(input.value, "old");
  input.value = "new";
  key("Enter");
  assertEq(await p, "new");
  p = modal.prompt("Имя:", "old");
  key("Escape");
  assertEq(await p, null);
  p = modal.prompt("Имя:", "");
  last(".modal-input").value = "q";
  last(".modal-ok").click();
  assertEq(await p, "q");
});

test("modal.pickColor: 8 colours + none", async () => {
  let p = modal.pickColor(null);
  assertEq(lastAll(".swatch").length, 8);
  const c = lastAll(".swatch")[2].dataset.color;
  lastAll(".swatch")[2].click();
  assertEq(await p, c);
  p = modal.pickColor(c);
  last(".swatch-none").click();
  assertEq(await p, null);
  p = modal.pickColor(null);
  key("Escape");
  assertEq(await p, undefined);
});

test("modal focus trap wraps Tab", async () => {
  const p = modal.confirm("x");
  const btns = lastAll("button");
  btns[btns.length - 1].focus();
  const ev = new KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true });
  document.activeElement.dispatchEvent(ev);
  assertEq(ev.defaultPrevented, true);
  assertEq(document.activeElement, btns[0]);
  key("Escape");
  await p;
});

const G = (id, name, parent_id = null, kind = "user") => ({ id, name, parent_id, kind });
const { filterGroupPaths } = modal;

test("buildGroupPaths: full paths, no target, no trash, ru collator", () => {
  const gs = [G(1, "Документы"), G(2, "Лицензия", 1), G(3, "!УДАЛЕНИЕ!", null, "trash"), G(4, "Архив"), G(5, "Файл 10"), G(6, "Файл 2")];
  assertEq(modal.buildGroupPaths(gs, 4).map((x) => x.path), ["Документы", "Документы / Лицензия", "Файл 2", "Файл 10"]);
  assertEq(modal.buildGroupPaths(gs, 4).map((x) => x.id), [1, 2, 6, 5]);
});

test("filterGroupPaths is case-insensitive substring", () => {
  const items = modal.buildGroupPaths([G(1, "Документы"), G(2, "Лицензия", 1), G(4, "Архив")]);
  assertEq(filterGroupPaths(items, " ЛИЦ").map((x) => x.id), [2]);
  assertEq(filterGroupPaths(items, "").length, 3);
});

test("modal.pickGroup: filter, Enter picks first, click picks, Esc cancels", async () => {
  const items = modal.buildGroupPaths([G(1, "Документы"), G(2, "Лицензия", 1), G(4, "Архив")]);
  let p = modal.pickGroup("Куда?", items);
  assertEq(lastAll(".group-item").length, 3);
  const input = last(".modal-input");
  input.value = "лиц";
  input.dispatchEvent(new Event("input"));
  assertEq(lastAll(".group-item").length, 1);
  key("Enter");
  assertEq(await p, 2);
  p = modal.pickGroup("Куда?", items);
  lastAll(".group-item")[0].click();
  assertEq(await p, 4); // «Архив» первый по алфавиту
  p = modal.pickGroup("Куда?", items);
  key("Escape");
  assertEq(await p, undefined);
});
