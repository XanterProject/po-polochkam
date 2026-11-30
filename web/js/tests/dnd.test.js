import { test, assertEq } from "./harness.js";
import { rollbackFiles } from "../dnd.js";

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
