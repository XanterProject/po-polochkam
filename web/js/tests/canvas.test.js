import { test, assertEq } from "./harness.js";
import { createStore } from "../store.js";
import { createCamera } from "../camera.js";
import { createCanvas } from "../canvas.js";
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
