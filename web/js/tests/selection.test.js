import { test, assertEq } from "./harness.js";
import { createSelection, handleClick, rectsIntersect } from "../selection.js";

const ids = [1, 2, 3, 4, 5, 6];

test("range selects inclusive span in either direction", () => {
  const s = createSelection();
  s.range(ids, 2, 4);
  assertEq(s.ids(), [2, 3, 4]);
  s.range(ids, 5, 3);
  assertEq(s.ids(), [3, 4, 5]);
  s.range(ids, 4, 4);
  assertEq(s.ids(), [4]);
});

test("range with unknown id selects nothing new", () => {
  const s = createSelection();
  s.set([1]);
  s.range(ids, 1, 99);
  assertEq(s.ids(), [1]);
});

test("toggle adds and removes", () => {
  const s = createSelection();
  s.toggle(3);
  assertEq(s.has(3), true);
  s.toggle(5);
  assertEq(s.ids(), [3, 5]);
  s.toggle(3);
  assertEq(s.has(3), false);
  assertEq(s.size(), 1);
});

test("set, clear and onChange fire only on real changes", () => {
  const s = createSelection();
  let n = 0;
  const off = s.onChange(() => n++);
  s.set([1, 2]);
  s.set([2, 1]); // то же множество
  assertEq(n, 1);
  s.clear();
  s.clear();
  assertEq(n, 2);
  off();
  s.toggle(1);
  assertEq(n, 2);
});

test("handleClick: plain selects one, ctrl toggles, shift ranges from anchor", () => {
  const s = createSelection();
  handleClick(s, 2, {}, ids);
  assertEq(s.ids(), [2]);
  handleClick(s, 4, { ctrl: true }, ids);
  assertEq(s.ids(), [2, 4]);
  handleClick(s, 6, { shift: true }, ids); // якорь — последний кликнутый (4)
  assertEq(s.ids(), [4, 5, 6]);
  handleClick(s, 1, { shift: true }, ids);
  assertEq(s.ids(), [1, 2, 3, 4]);
  handleClick(s, 3, {}, ids);
  assertEq(s.ids(), [3]);
});

test("handleClick: shift without order list acts as plain click", () => {
  const s = createSelection();
  handleClick(s, 2, {}, null);
  handleClick(s, 5, { shift: true }, null);
  assertEq(s.ids(), [5]);
});

test("rectsIntersect", () => {
  const a = { x: 0, y: 0, w: 10, h: 10 };
  assertEq(rectsIntersect(a, { x: 9, y: 9, w: 5, h: 5 }), true);
  assertEq(rectsIntersect(a, { x: 10, y: 0, w: 5, h: 5 }), false);
  assertEq(rectsIntersect(a, { x: -5, y: -5, w: 4, h: 4 }), false);
});
