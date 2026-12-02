import { test, assertEq } from "./harness.js";
import { createStore } from "../store.js";
import { createCamera } from "../camera.js";
import { createCanvas, gridCss } from "../canvas.js";
import { resizedSize, canDropGroup } from "../groupdrag.js";
import { buildVoidIndex } from "../voidindex.js";
import { HEADER_H, PAD } from "../layout.js";

const group = (id, name, parent_id = null, extra = {}) => ({
  id, parent_id, name, kind: "user", x: 0, y: 0, color: null, collapsed: null, tags: [], ...extra,
});
const file = (id, name, group_id) => ({
  id, path: "C:\\s\\" + name, source_root: "C:\\s", rel_path: name, name, ext: "", size: 1,
  mtime_ns: 1, group_id, tags: [],
});

function setup(o = {}, settings = { camera: { x: 0, y: 0, zoom: 1 } }) {
  const el = document.createElement("div");
  el.style.cssText = "position:absolute;left:0;top:0;width:800px;height:600px;overflow:hidden";
  document.body.appendChild(el);
  const store = createStore();
  const camera = createCamera({ x: 0, y: 0, zoom: 1 }, { reducedMotion: () => true });
  const sent = [];
  const conn = { send: (type, payload) => (sent.push([type, payload]), Promise.resolve({})) };
  const canvas = createCanvas(el, store, camera, conn);
  store.applySnapshot({ settings, groups: [], files: [], tags: [], links: [], ...o });
  return { el, store, camera, canvas, sent, done: () => (canvas.pause(), el.remove()) };
}
const pt = (cam, wx, wy) => cam.worldToScreen({ x: wx, y: wy });

test("groupAt returns top-level group at LOD", () => {
  const t = setup({ groups: [group(1, "G"), group(2, "S", 1)], files: [file(1, "a", 2)] });
  try {
    const inSub = { x: PAD + 20, y: HEADER_H + PAD + 10 }; // мир: внутри подгруппы
    assertEq(t.canvas.groupAt(pt(t.camera, inSub.x, inSub.y)), 2);
    assertEq(t.canvas.fileAt(pt(t.camera, 2 * PAD + 5, 2 * (HEADER_H + PAD) + 5)), 1);
    t.camera.set({ x: 0, y: 0, zoom: 0.2 });
    assertEq(t.canvas.groupAt(pt(t.camera, inSub.x, inSub.y)), 1);
    assertEq(t.canvas.fileAt(pt(t.camera, 2 * PAD + 5, 2 * (HEADER_H + PAD) + 5)), null);
    assertEq(t.canvas.groupAt(pt(t.camera, 5000, 5000)), null);
  } finally {
    t.done();
  }
});

test("focusGroup expands collapsed ancestors and stays out of LOD", () => {
  const t = setup({
    groups: [group(1, "G", null, { x: 3000, y: 2000, collapsed: true }), group(2, "S", 1)],
    files: [file(1, "a", 2)],
  }, { camera: { x: 0, y: 0, zoom: 0.1 } });
  try {
    assertEq(t.canvas.boxOf(2), null);
    t.canvas.focusGroup(2);
    assertEq(t.store.isCollapsed(1), false);
    assertEq(t.sent.filter(([ty]) => ty === "group.update").map(([, p]) => p), [{ id: 1, collapsed: false }]);
    const b = t.canvas.boxOf(2);
    const cam = t.camera.get();
    if (cam.zoom < 0.4) throw new Error("zoom " + cam.zoom);
    const tl = t.camera.worldToScreen(b);
    if (tl.x < 0 || tl.y < 0 || tl.x > 800 || tl.y > 600) throw new Error("group off screen " + JSON.stringify(tl));
  } finally {
    t.done();
  }
});

test("focusGroup aligns a too-tall group by its top-left", () => {
  const files = Array.from({ length: 300 }, (_, i) => file(i + 1, "f" + i, 1));
  const t = setup({ groups: [group(1, "G", null, { x: 100, y: 100, collapsed: false })], files });
  try {
    t.canvas.focusGroup(1);
    const tl = t.camera.worldToScreen(t.canvas.boxOf(1));
    assertEq([Math.round(tl.x) >= 0, Math.round(tl.y)], [true, 40]);
    if (t.camera.get().zoom < 0.4) throw new Error("zoom " + t.camera.get().zoom);
  } finally {
    t.done();
  }
});

test("dblclick over a group does not prompt; over empty space prompts", () => {
  const t = setup({ groups: [group(1, "G")] });
  const prompts = () => document.querySelectorAll(".modal").length;
  try {
    const r = t.el.getBoundingClientRect();
    const fire = (x, y) => t.el.dispatchEvent(new MouseEvent("dblclick", { bubbles: true, clientX: r.left + x, clientY: r.top + y }));
    fire(100, HEADER_H + 15); // тело группы; target = el, как при захвате указателя
    assertEq(prompts(), 0);
    fire(700, 500);
    assertEq(prompts(), 1);
  } finally {
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })); // закрыть модалку
    t.done();
  }
});

test("camera loaded once from first snapshot; later echoes ignored", () => {
  const t = setup({}, { theme: "dark" }); // в snapshot камеры нет
  try {
    t.camera.set({ x: 5, y: 6, zoom: 1.5 });
    t.store.applyPatch({ settings: { camera: { x: 900, y: 900, zoom: 0.2 } } });
    assertEq(t.camera.get(), { x: 5, y: 6, zoom: 1.5 });
  } finally {
    t.done();
  }
});

const frames = async (n = 2) => {
  for (let i = 0; i < n; i++) await new Promise((r) => requestAnimationFrame(() => r()));
};
const vfile = (id, name, x, y, extra = {}) => ({ ...file(id, name, null), x, y, ...extra });

test("ext badge follows the display name of a renamed file", async () => {
  const t = setup({ files: [vfile(1, "a.txt", 300, 200, { ext: "txt", new_name: "a.pdf" }),
                            vfile(2, "b.txt", 300, 260, { ext: "txt", new_name: "b" })] });
  try {
    await frames();
    const badge = (id) => t.el.querySelector(`.card-file[data-id="${id}"] .ext-badge`);
    assertEq([badge(1).textContent, badge(1).hidden], ["PDF", false]);
    assertEq(badge(2).hidden, true);
  } finally {
    t.done();
  }
});

test("void items and folder cards render at x,y and are hit-testable", async () => {
  const t = setup({
    groups: [group(1, "G", null, { x: 1000, y: 1000 })],
    files: [vfile(1, "a.txt", 300, 200, { ext: ".txt" }), vfile(2, "Папка", 300, 260, { kind: "dir" }), { ...file(3, "Вложенная", 1), kind: "dir" }],
  });
  try {
    await frames();
    const n = t.el.querySelector('.card-file[data-id="1"]');
    assertEq([n.style.left, n.style.top, n.classList.contains("card-dir")], ["300px", "200px", false]);
    assertEq(t.canvas.boxOf(1, "file").x, 300);
    assertEq(t.canvas.fileAt(pt(t.camera, 305, 205)), 1);
    assertEq(t.canvas.groupAt(pt(t.camera, 305, 205)), null);
    const d = t.el.querySelector('.card-file[data-id="2"]');
    assertEq([d.classList.contains("card-dir"), d.querySelector(".card-icon").textContent, d.querySelector(".ext-badge").hidden],
      [true, "📁", true]);
    assertEq(n.querySelector(".card-icon").hidden, true);
    t.camera.set({ x: 0, y: 0, zoom: 0.2 }); // LOD: карточки в пустоте — скоплением без текста
    await frames();
    assertEq(t.el.querySelector('.card-file[data-id="1"]'), null);
    assertEq(t.el.querySelectorAll(".void-cluster").length, 1);
    assertEq(t.el.querySelector('.card-file[data-id="3"]'), null);
  } finally {
    t.done();
  }
});

test("grid background follows camera", async () => {
  assertEq(gridCss({ x: 0, y: 0, zoom: 1 }), {
    size: "120px 120px, 120px 120px, 24px 24px, 24px 24px", position: "0px 0px", coarse: false, off: false,
  });
  const g = gridCss({ x: 10, y: 5, zoom: 2 });
  assertEq([g.size.split(", ")[2], g.position], ["48px 48px", "-20px -10px"]);
  assertEq([gridCss({ x: 0, y: 0, zoom: 0.2 }).coarse, gridCss({ x: 0, y: 0, zoom: 0.03 }).off], [true, true]);
  const t = setup();
  try {
    t.camera.set({ x: 10, y: 5, zoom: 2 });
    await frames();
    assertEq(t.el.style.backgroundPosition.split(",")[0].trim(), "-20px -10px");
    assertEq(t.el.classList.contains("grid"), true);
  } finally {
    t.done();
  }
});

test("resizedSize clamps to minimum", () => {
  assertEq(resizedSize("e", { w: 632, h: 100 }, 50, 999), { w: 682 });
  assertEq(resizedSize("s", { w: 632, h: 300 }, 0, -500), { h: 120 });
  assertEq(resizedSize("se", { w: 300, h: 200 }, -500, 30), { w: 220, h: 230 });
});

test("canDropGroup: not self, descendant, parent or trash", () => {
  const s = createStore();
  s.applySnapshot({
    settings: {}, files: [], tags: [], links: [],
    groups: [group(1, "A"), group(2, "B", 1), group(3, "C", 2), group(4, "D"), group(9, "!УДАЛЕНИЕ!", null, { kind: "trash" })],
  });
  const c = (a, b) => canDropGroup(s, a, b);
  assertEq([c(1, 2), c(1, 3), c(1, 1), c(1, 4), c(4, 9), c(9, 1), c(2, 1), c(3, 4), c(3, 1), c(1, 99)],
    [false, false, false, true, false, false, false, true, true, false]);
});

test("dblclick on any file or folder card (void or in a group) opens properties; no new group prompt", async () => {
  const t = setup({ groups: [group(1, "G", null, { x: 400, y: 0 })], files: [vfile(1, "П", 100, 100, { kind: "dir" }), vfile(2, "f", 100, 200), { ...file(3, "В", 1), kind: "dir" }] });
  const opened = [];
  t.canvas.onOpenCard = (id) => opened.push(id);
  try {
    await frames();
    const modals = document.querySelectorAll(".modal").length; // модалка прошлого теста может ещё закрываться
    const fire = (id) => t.el.querySelector(`.card-file[data-id="${id}"]`).dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
    fire(1);
    fire(2);
    fire(3);
    assertEq(opened, [1, 2, 3]);
    assertEq(document.querySelectorAll(".modal").length, modals);
  } finally {
    t.done();
  }
});

test("click on empty canvas fires onBackgroundClick; drag pans instead", () => {
  const t = setup({ groups: [group(1, "G", null, { x: 1000, y: 1000 })] });
  let clicks = 0;
  t.canvas.onBackgroundClick = () => clicks++;
  try {
    const r = t.el.getBoundingClientRect();
    const ev = (type, x, y) => t.el.dispatchEvent(new PointerEvent(type, { bubbles: true, button: 0, buttons: 1, pointerId: 7, clientX: r.left + x, clientY: r.top + y }));
    ev("pointerdown", 50, 50);
    ev("pointerup", 51, 50);
    assertEq(clicks, 1);
    const cam = t.camera.get().x;
    ev("pointerdown", 50, 50);
    ev("pointermove", 150, 50);
    ev("pointerup", 150, 50);
    assertEq([clicks, t.camera.get().x !== cam], [1, true]);
  } finally {
    t.done();
  }
});

const manyVoid = (n, y0 = 2000) =>
  Array.from({ length: n }, (_, i) => vfile(i + 100, "v" + i, (i % 300) * 260, y0 + Math.floor(i / 300) * 40));

test("perf: group resize with 30k void items stays cheap per pointermove", async () => {
  const t = setup({
    groups: [group(1, "G", null, { collapsed: false })],
    files: [...manyVoid(30000), ...Array.from({ length: 20 }, (_, i) => file(i + 1, "f" + i, 1))],
  });
  try {
    await frames();
    const h = t.el.querySelector('.group[data-id="1"] .rz-e');
    const r = h.getBoundingClientRect();
    const x0 = r.left + r.width / 2;
    const y0 = r.top + 20;
    const ev = (target, type, x) => target.dispatchEvent(new PointerEvent(type, { bubbles: true, button: 0, buttons: 1, pointerId: 9, clientX: x, clientY: y0 }));
    ev(h, "pointerdown", x0);
    const N = 60;
    const t0 = performance.now();
    for (let i = 1; i <= N; i++) {
      ev(t.el, "pointermove", x0 + i * 3);
      t.canvas.flush();
    }
    const avg = (performance.now() - t0) / N;
    ev(t.el, "pointerup", x0 + N * 3);
    const upd = t.sent.filter(([ty, p]) => ty === "group.update" && p.w);
    assertEq(upd.length, 1);
    // замер: ~3.6 мс до кэша пустоты (layoutVoid и обход 30k корней на каждое движение), ~0.25 мс после
    if (avg > 2) throw new Error("resize move too slow: " + avg.toFixed(2) + " ms");
  } finally {
    t.done();
  }
});

test("LOD: dense void items render as a few clusters, not thousands of nodes", async () => {
  const t = setup({ files: manyVoid(30000, 0) }, { camera: { x: 0, y: 0, zoom: 0.05 } });
  try {
    await frames();
    assertEq(t.el.querySelectorAll(".card-file").length, 0);
    const n = t.el.querySelectorAll(".void-cluster").length;
    if (n === 0 || n > 200) throw new Error("clusters: " + n);
    t.camera.set({ x: 0, y: 0, zoom: 1 });
    await frames();
    const cards = t.el.querySelectorAll(".card-file").length;
    if (cards === 0 || cards > 600) throw new Error("cards: " + cards);
    assertEq(t.el.querySelectorAll(".void-cluster").length, 0);
    assertEq(t.canvas.fileAt(pt(t.camera, 105, 5)), 100);
    assertEq(t.canvas.boxOf(100, "file").x, 0);
  } finally {
    t.done();
  }
});

test("voidindex: cards straddling bucket edges are found; topmost wins", () => {
  const mk = (id, x, y) => ({ id, kind: "file", x, y, w: 200, h: 26, children: [] });
  const ix = buildVoidIndex([mk(1, 500, 500), mk(2, -10, -10), mk(3, 5000, 5000), mk(4, 510, 505)]);
  assertEq(ix.query({ x: 600, y: 515, w: 10, h: 5 }).map((b) => b.id).sort(), [1, 4]); // корзина (0,0), запрос в (1,1)
  assertEq(ix.query({ x: 0, y: 0, w: 5, h: 5 }).map((b) => b.id), [2]);
  assertEq(ix.at({ x: 520, y: 510 }).id, 4);
  assertEq(ix.at({ x: 3000, y: 3000 }), null);
  assertEq(ix.query({ x: -1e6, y: -1e6, w: 2e6, h: 2e6 }).length, 4);
  const cl = ix.clusters({ x: -1e6, y: -1e6, w: 2e6, h: 2e6 });
  assertEq(cl.map((c) => c.n).reduce((a, b) => a + b, 0), 4);
});

test("card shows the display name with ✎ for a renamed item; title is the original name", () => {
  const t = setup({ groups: [group(1, "G")], files: [{ ...file(1, "старое.txt", 1), new_name: "новое.txt" }, file(2, "b.txt", 1)] });
  try {
    t.canvas.flush();
    const card = (id) => t.el.querySelector(`.card-file[data-id="${id}"]`);
    assertEq(card(1).querySelector(".card-name").textContent, "новое.txt");
    assertEq(card(1).querySelector(".rename-mark").hidden, false);
    assertEq(card(1).querySelector(".rename-mark").textContent, "✎");
    assertEq(card(1).title, "старое.txt");
    assertEq(card(2).querySelector(".rename-mark").hidden, true);
    t.store.applyPatch({ upsert: { files: [{ ...file(1, "старое.txt", 1), new_name: null }] } });
    t.canvas.flush();
    assertEq(card(1).querySelector(".card-name").textContent, "старое.txt");
    assertEq(card(1).querySelector(".rename-mark").hidden, true);
  } finally {
    t.done();
  }
});
