import { test, assertEq } from "./harness.js";
import { plural, summaryText, resumeText, clampInterval, formatCount, nothingToApply } from "../apply.js";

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
  const t = summaryText({ moves: 12, to_trash: 3, to_unsorted: 4, links: 2, rmdirs: 5 });
  assertEq(t,
    "Будет перемещено 12 файлов, из них 3 в !УДАЛЕНИЕ!, 4 в „Не распределённое“; ярлыков 2; будет удалено пустых папок 5.\n" +
    "УВЕРЕНЫ? Данное действие не обратимо.");
  assertEq(summaryText({ moves: 1, to_trash: 0, to_unsorted: 0, links: 0, rmdirs: 0 }).startsWith("Будет перемещено 1 файл, "), true);
  assertEq(summaryText({ moves: 22, to_trash: 0, to_unsorted: 0, links: 0, rmdirs: 0 }).startsWith("Будет перемещено 22 файла, "), true);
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
});
