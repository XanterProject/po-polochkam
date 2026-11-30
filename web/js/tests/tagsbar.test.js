import { test, assertEq } from "./harness.js";
import { createStore } from "../store.js";
import { createTagsBar, fillChips } from "../tagsbar.js";
import { closeMenu } from "../menu.js";

const group = (id, name, tags = []) => ({
  id, parent_id: null, name, kind: "user", x: 0, y: 0, color: null, collapsed: null, tags,
});
const mkTags = (n) => Array.from({ length: n }, (_, i) => ({ id: i + 1, name: "Тег номер " + (i + 1) }));

function setup(tags, groups = [], width = 420) {
  document.querySelectorAll("#tb-test").forEach((x) => x.remove());
  const host = document.createElement("div");
  host.id = "tb-test";
  host.style.cssText = `position:absolute;left:0;top:0;width:${width}px`;
  const el = document.createElement("div");
  el.id = "tagsbar";
  host.appendChild(el);
  document.body.appendChild(host);
  const store = createStore();
  store.applySnapshot({ settings: {}, groups, files: [], tags, links: [], scan: { running: false, scanned: 0 } });
  const sent = [];
  const conn = { send: (type, payload) => (sent.push([type, payload]), Promise.resolve({})) };
  const bar = createTagsBar({ el, store, conn, overlayRoot: document.body });
  return { el, store, sent, bar, done: () => host.remove() };
}
const names = (el) => [...el.querySelectorAll(".tags-row .tag")].map((c) => c.textContent);
const more = (el) => el.querySelector(".tags-more");

test("tagsbar sorts chips with ru collator and marks unused", () => {
  const t = setup(
    [{ id: 1, name: "яблоко" }, { id: 2, name: "Арбуз" }, { id: 3, name: "тег10" }, { id: 4, name: "тег2" }],
    [group(1, "G", [2])]);
  try {
    assertEq(names(t.el), ["Арбуз", "тег2", "тег10", "яблоко"]);
    const unused = [...t.el.querySelectorAll(".tag--unused")].map((c) => c.textContent);
    assertEq(unused, ["тег2", "тег10", "яблоко"]);
    assertEq(t.el.querySelector(".tags-add").textContent, "+");
  } finally {
    t.done();
  }
});

test("tagsbar unused highlight follows attach and detach", () => {
  const t = setup([{ id: 1, name: "a" }], [group(1, "G")]);
  try {
    assertEq(t.el.querySelectorAll(".tag--unused").length, 1);
    t.store.applyPatch({ upsert: { groups: [group(1, "G", [1])] } });
    assertEq(t.el.querySelectorAll(".tag--unused").length, 0);
    t.store.applyPatch({ upsert: { groups: [group(1, "G", [])] } });
    assertEq(t.el.querySelectorAll(".tag--unused").length, 1);
  } finally {
    t.done();
  }
});

test("tagsbar shows 'ещё N' on overflow and expands", () => {
  const t = setup(mkTags(40));
  try {
    const m = more(t.el);
    assertEq(m.hidden, false);
    const n = +/ещё (\d+)/.exec(m.textContent)[1];
    assertEq(n > 0 && n < 40, true);
    m.click();
    assertEq(m.textContent, "▴ свернуть");
    m.click();
    assertEq(/^▾ ещё \d+$/.test(more(t.el).textContent), true);
  } finally {
    t.done();
  }
});

test("tagsbar has no 'ещё' when everything fits", () => {
  const t = setup(mkTags(2), [], 800);
  try {
    assertEq(more(t.el).hidden, true);
  } finally {
    t.done();
  }
});

test("tag context menu: change and delete", () => {
  const t = setup([{ id: 1, name: "a" }]);
  try {
    t.el.querySelector(".tag").dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: 50, clientY: 50 }));
    const items = [...document.querySelectorAll(".ctx-menu .ctx-item")].map((b) => b.textContent);
    assertEq(items, ["Изменить1", "Удалить2"]);
  } finally {
    closeMenu();
    t.done();
  }
});

test("fillChips renders names with detach buttons", () => {
  const slot = document.createElement("span");
  fillChips(slot, [{ id: 3, name: "x" }, { id: 4, name: "y" }]);
  assertEq([...slot.querySelectorAll(".tag")].map((c) => [c.dataset.tag, c.firstChild.textContent]), [["3", "x"], ["4", "y"]]);
  assertEq(slot.querySelectorAll(".tag-x").length, 2);
  fillChips(slot, []);
  assertEq(slot.children.length, 0);
});
