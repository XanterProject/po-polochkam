import { test, assertEq } from "./harness.js";
import { rollbackFiles, placeFiles } from "../dnd.js";

const f = (id, group_id, extra = {}) => ({ id, name: "f" + id, group_id, tags: [], ...extra });
const lookup = (arr) => (id) => arr.find((x) => x.id === id);

test("rollback restores files still in the target group", () => {
  const prev = [f(1, null), f(2, 7)];
  const cur = [f(1, 5), f(2, 5)];
  assertEq(rollbackFiles(prev, 5, lookup(cur)), [f(1, null), f(2, 7)]);
});

test("rollback leaves files moved by a later operation alone", () => {
  const prev = [f(1, null), f(2, null)];
  const cur = [f(1, 5), f(2, 9)]; // 2 переложен другой операцией
  assertEq(rollbackFiles(prev, 5, lookup(cur)).map((x) => x.id), [1]);
});

test("rollback preserves other fields changed meanwhile", () => {
  const prev = [f(1, null, { name: "old", tags: [] })];
  const cur = [f(1, 5, { name: "renamed", tags: [3] })];
  assertEq(rollbackFiles(prev, 5, lookup(cur)), [f(1, null, { name: "renamed", tags: [3] })]);
});

test("rollback skips files that disappeared", () => {
  assertEq(rollbackFiles([f(1, null)], 5, () => undefined), []);
});

test("placeFiles: void offsets +24 by y, group/sidebar clear x,y", () => {
  const prev = [f(1, 7), f(2, null, { x: 1, y: 2 })];
  assertEq(placeFiles(prev, null, { x: 10, y: 20 }).map((x) => [x.id, x.group_id, x.x, x.y]),
    [[1, null, 10, 20], [2, null, 10, 44]]);
  assertEq(placeFiles(prev, 5, null).map((x) => [x.group_id, x.x, x.y]), [[5, null, null], [5, null, null]]);
});

test("rollback restores void placement and group", () => {
  const prev = [f(1, null), f(2, 7), f(3, null, { x: 5, y: 6 })];
  const placed = placeFiles(prev, null, { x: 10, y: 20 });
  const cur = [...placed.slice(0, 2), f(3, null, { x: 99, y: 99 })]; // 3 переложен другой операцией
  assertEq(rollbackFiles(prev, null, lookup(cur), { x: 10, y: 20 }).map((x) => [x.id, x.group_id, x.x, x.y]),
    [[1, null, null, null], [2, 7, null, null]]);
});

test("rollback returns a void item from a group to its spot", () => {
  const prev = [f(1, null, { x: 5, y: 6 })];
  const cur = [f(1, 3, { x: null, y: null })];
  assertEq(rollbackFiles(prev, 3, lookup(cur)), [f(1, null, { x: 5, y: 6 })]);
  // в панель (gid null без координат): элемент, который тем временем положили в пустоту, не трогаем
  assertEq(rollbackFiles([f(2, 4)], null, lookup([f(2, null, { x: 1, y: 1 })])), []);
});
