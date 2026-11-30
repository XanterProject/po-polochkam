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
    "1:Открыть файл", "2:Открыть путь", "3:Свойства", "4:Сбросить в нераспределённое", "5:Удалить", "6:Копировать путь",
  ]);
});

test("multi-file menu: only 4, 5, 6 active", () => {
  const items = menuFor("file", { id: 1 }, store(), { count: 3 });
  assertEq(items.map((i) => !!i.disabled), [true, true, true, false, false, false]);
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
  assertEq(calls, [["openFile", 7], ["copyPath", 7]]);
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
