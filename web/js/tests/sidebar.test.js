import { test, assertEq } from "./harness.js";
import { filterFiles, extensionsOf, visibleRange, filesWord, ROW_H } from "../sidebar.js";

const f = (id, name, ext) => ({ id, name, ext });
const files = [f(1, "Отчёт.PDF", ".pdf"), f(2, "Report.pdf", "pdf"), f(3, "Счёт.xlsx", ".xlsx"), f(4, "README", "")];

test("filterFiles: case-insensitive substring and extension", () => {
  assertEq(filterFiles(files, "отчёт", "").map((x) => x.id), [1]);
  assertEq(filterFiles(files, "REP", "").map((x) => x.id), [2]);
  assertEq(filterFiles(files, "", "pdf").map((x) => x.id), [1, 2]);
  assertEq(filterFiles(files, "re", "pdf").map((x) => x.id), [2]);
  assertEq(filterFiles(files, "  ", "").length, 4);
  assertEq(filterFiles(files, "", "noext").map((x) => x.id), [4]);
});

test("extensionsOf: unique, normalised, sorted", () => {
  assertEq(extensionsOf(files), ["", "pdf", "xlsx"]);
});

test("visibleRange covers the viewport with overscan and clamps", () => {
  assertEq(ROW_H, 28);
  assertEq(visibleRange(0, 280, 1000, 28, 2), [0, 12]);
  assertEq(visibleRange(2800, 280, 1000, 28, 2), [98, 112]);
  assertEq(visibleRange(0, 280, 5, 28, 2), [0, 5]);
  assertEq(visibleRange(0, 280, 0, 28, 2), [0, 0]);
});

test("filesWord pluralises in Russian", () => {
  assertEq([1, 2, 5, 11, 21, 22, 25].map(filesWord), ["1 файл", "2 файла", "5 файлов", "11 файлов", "21 файл", "22 файла", "25 файлов"]);
});
