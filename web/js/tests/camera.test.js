import { test, assertEq } from "./harness.js";
import { createCamera } from "../camera.js";

const near = (a, b, msg) => {
  if (Math.abs(a - b) > 1e-9) throw new Error(`${msg}: ожидалось ${b}, получено ${a}`);
};

test("camera screenToWorld roundtrip", () => {
  const c = createCamera({ x: 120, y: -40, zoom: 2.5 });
  const w = c.screenToWorld({ x: 300, y: 70 });
  near(w.x, 120 + 300 / 2.5, "x");
  near(w.y, -40 + 70 / 2.5, "y");
  const p = c.worldToScreen(w);
  near(p.x, 300, "sx");
  near(p.y, 70, "sy");
  c.panBy(50, -20);
  const p2 = c.worldToScreen(w);
  near(p2.x, 350, "pan x");
  near(p2.y, 50, "pan y");
});

test("zoomAt keeps point under cursor", () => {
  const c = createCamera({ x: 10, y: 20, zoom: 1 });
  let changes = 0;
  c.onChange(() => changes++);
  const pt = { x: 400, y: 250 };
  const before = c.screenToWorld(pt);
  c.zoomAt(pt, 1.7);
  const after = c.screenToWorld(pt);
  near(after.x, before.x, "x");
  near(after.y, before.y, "y");
  near(c.get().zoom, 1.7, "zoom");
  c.zoomAt(pt, 1000);
  assertEq(c.get().zoom, 4);
  c.zoomAt(pt, 1e-6);
  assertEq(c.get().zoom, 0.05);
  near(c.screenToWorld(pt).x, before.x, "x after clamp");
  assertEq(changes, 3);
});

test("animateTo reaches target with easeOutCubic", () => {
  const frames = [];
  let t = 0;
  const c = createCamera({ x: 0, y: 0, zoom: 1 }, {
    raf: (fn) => frames.push(fn), now: () => t, reducedMotion: () => false,
  });
  c.animateTo({ x: 100, y: 0, zoom: 2 }, 300);
  t = 150;
  frames.shift()(t);
  // easeOutCubic(0.5) = 1 - 0.5^3 = 0.875
  near(c.get().x, 87.5, "mid x");
  t = 300;
  frames.shift()(t);
  assertEq(c.get(), { x: 100, y: 0, zoom: 2 });
  assertEq(frames.length, 0);
  const c2 = createCamera({ x: 0, y: 0, zoom: 1 }, { raf: (fn) => frames.push(fn), reducedMotion: () => true });
  c2.animateTo({ x: 5, y: 6, zoom: 3 });
  assertEq(c2.get(), { x: 5, y: 6, zoom: 3 });
});
