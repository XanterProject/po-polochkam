import { test, assertEq } from "./harness.js";
import { plural, summaryText, resumeText, clampInterval, formatCount, nothingToApply, sourceWorkCount, removeSourceText, progressText } from "../apply.js";

test("sourceWorkCount: файлы источника с группой или тегами, ещё лежащие в нём", () => {
  const files = [
    { path: "D:\\src\\a.txt", group_id: 3, tags: [] },
    { path: "d:\\SRC\\sub\\b.txt", group_id: null, tags: [1] },
    { path: "D:\\src\\c.txt", group_id: null, tags: [] },        // не разложен
    { path: "D:\\src2\\d.txt", group_id: 3, tags: [] },          // другой источник с похожим именем
    { path: "D:\\out\\G\\e.txt", group_id: 3, tags: [] },        // уже перенесён в назначение
  ];
  assertEq(sourceWorkCount(files, "D:\\src"), 2);
  assertEq(sourceWorkCount(files, "D:\\src\\"), 2);
  assertEq(sourceWorkCount(files, "D:\\nope"), 0);
  assertEq(sourceWorkCount([], "D:\\src"), 0);
});

test("removeSourceText: с раскладкой и без", () => {
  assertEq(removeSourceText("D:\\src", 5),
    "Убрать источник „D:\\src“? 5 файлов из него разложены по группам — их раскладка будет потеряна.");
  assertEq(removeSourceText("D:\\src", 1),
    "Убрать источник „D:\\src“? 1 файл из него разложен по группам — его раскладка будет потеряна.");
  assertEq(removeSourceText("D:\\src", 0), "Убрать источник „D:\\src“?");
});

test("progressText", () => {
  assertEq(progressText(1500, 30000).replace(/\s/g, " "), "Применение… 1 500 из 30 000");
});

test("plural: русские формы", () => {
  const f = (n) => plural(n, "файл", "файла", "файлов");
  assertEq([0, 1, 2, 4, 5, 11, 12, 14, 21, 22, 25, 101, 111, 112].map(f),
    ["файлов", "файл", "файла", "файла", "файлов", "файлов", "файлов", "файлов", "файл", "файла", "файлов", "файл", "файлов", "файлов"]);
});

test("formatCount: разделитель тысяч по-русски", () => {
  assertEq(formatCount(12500).replace(/\s/g, " "), "12 500");
  assertEq(formatCount(0), "0");
  assertEq(formatCount(undefined), "0");
});

test("summaryText: текст подтверждения", () => {
  const t = summaryText({ moves: 12, dirs: 3, to_trash: 3, to_unsorted: 4, links: 2, rmdirs: 5, skipped_dirs: 0 });
  assertEq(t,
    "Будет перемещено 12 файлов и 3 папки, из них 3 в !УДАЛЕНИЕ!, 4 в „Не распределённое“; ярлыков 2; будет удалено пустых папок 5.\n" +
    "УВЕРЕНЫ? Данное действие не обратимо.");
  const one = { moves: 1, dirs: 1, to_trash: 0, to_unsorted: 0, links: 0, rmdirs: 0 };
  assertEq(summaryText(one).startsWith("Будет перемещено 1 файл и 1 папка, "), true);
  assertEq(summaryText({ ...one, moves: 22, dirs: 5 }).startsWith("Будет перемещено 22 файла и 5 папок, "), true);
  assertEq(summaryText({ ...one, dirs: undefined }).startsWith("Будет перемещено 1 файл и 0 папок, "), true);
});

test("summaryText: предупреждение о папках, которые не будут перенесены", () => {
  const t = summaryText({ moves: 2, dirs: 1, to_trash: 0, to_unsorted: 0, links: 0, rmdirs: 0, skipped_dirs: 2 });
  assertEq(t.endsWith("Папок не будет перенесено: 2 — внутри них лежит папка назначения.\nУВЕРЕНЫ? Данное действие не обратимо."), true);
  assertEq(summaryText({ moves: 2, dirs: 1, to_trash: 0, to_unsorted: 0, links: 0, rmdirs: 0, skipped_dirs: 0 }).includes("Папок не будет"), false);
});

test("summaryText: строка «Переименовать: N» только при renames > 0", () => {
  const base = { moves: 2, dirs: 0, to_trash: 0, to_unsorted: 0, links: 0, rmdirs: 0, skipped_dirs: 0 };
  assertEq(summaryText({ ...base, renames: 3 }),
    "Будет перемещено 2 файла и 0 папок, из них 0 в !УДАЛЕНИЕ!, 0 в „Не распределённое“; ярлыков 0; будет удалено пустых папок 0.\n" +
    "Переименовать: 3\n" +
    "УВЕРЕНЫ? Данное действие не обратимо.");
  assertEq(summaryText({ ...base, renames: 0 }).includes("Переименовать"), false);
  assertEq(summaryText(base).includes("Переименовать"), false);
});

test("summaryText: «Не будет переименовано: N» только при renames_skipped > 0", () => {
  const base = { moves: 2, dirs: 0, to_trash: 0, to_unsorted: 0, links: 0, rmdirs: 0, skipped_dirs: 0 };
  assertEq(summaryText({ ...base, renames: 1, renames_skipped: 2 }).endsWith(
    "Переименовать: 1\nНе будет переименовано: 2\nУВЕРЕНЫ? Данное действие не обратимо."), true);
  assertEq(summaryText({ ...base, renames_skipped: 0 }).includes("Не будет переименовано"), false);
});

test("resumeText: формы слова «операция»", () => {
  assertEq(resumeText(5), "Предыдущее применение прервано, осталось 5 операций. Продолжить?");
  assertEq(resumeText(1), "Предыдущее применение прервано, осталась 1 операция. Продолжить?");
  assertEq(resumeText(3), "Предыдущее применение прервано, осталось 3 операции. Продолжить?");
});

test("clampInterval: 1..120, мусор -> null", () => {
  assertEq([clampInterval("10"), clampInterval("0"), clampInterval("-5"), clampInterval("500"), clampInterval("7.6"), clampInterval(" 30 ")],
    [10, 1, 1, 120, 8, 30]);
  assertEq([clampInterval(""), clampInterval("abc"), clampInterval("   ")], [null, null, null]);
});

test("nothingToApply", () => {
  assertEq(nothingToApply({ moves: 0, links: 0, rmdirs: 0 }), true);
  assertEq(nothingToApply({ moves: 0, links: 1, rmdirs: 0 }), false);
  assertEq(nothingToApply({ moves: 0, dirs: 2, links: 0, rmdirs: 0 }), false);
  assertEq(nothingToApply({ moves: 0, dirs: 0, links: 0, rmdirs: 0, skipped_dirs: 3 }), true);
  assertEq(nothingToApply({ moves: 0, dirs: 0, links: 0, rmdirs: 0, renames: 1 }), false);
});
