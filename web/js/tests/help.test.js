import { test, assertEq } from "./harness.js";
import { HELP_SECTIONS, debugRows, createHelp, addPageError, pageErrorItems, mergeErrors, localIso } from "../help.js";

const nb = (s) => s.replace(/\s/g, " ");
const tick = (ms = 10) => new Promise((r) => setTimeout(r, ms));
async function until(fn, what) {
  for (let i = 0; i < 200; i++) {
    if (fn()) return;
    await tick();
  }
  throw new Error("не дождались: " + what);
}

test("help: разделы и ключевые правила", () => {
  assertEq(HELP_SECTIONS.map((s) => s.title),
    ["Полотно", "Панель и дерево", "Выделение", "Перетаскивание", "Меню и клавиши", "Теги", "Опрос", "Применить"]);
  const all = HELP_SECTIONS.flatMap((s) => s.items).join("\n");
  for (const need of ["нераскрытая папка", "раскрытая папка обрабатывается по своему содержимому", "опустевшая", "Esc", "Пустая группа",
    "последним, за чертой, — удалить", "«Сбросить в нераспределённое» нет", "«Открыть путь»", "F2",
    "«Преобразовать в группу»", "через запятую", "«Разобрать папку» (Alt+R)"]) {
    assertEq(all.includes(need), true, need);
  }
});

test("debugRows: без ответа сервера и с ответом", () => {
  const ctx = { connected: true, items: 1200, visibleUnsorted: 40, scan: { running: false, scanned: 0 } };
  const bare = debugRows(null, ctx).map(([k, v]) => [k, nb(v)]);
  assertEq(bare[0], ["Соединение", "установлено"]);
  assertEq(bare[2], ["Элементов в базе", "1 200"]);
  assertEq(bare[3], ["Применение", "—"]);
  assertEq(bare[6], ["Версия схемы БД", "—"]);
  const info = { schema_version: 2, applying: true, pending_run: { run_id: 4, remaining: 3 },
    scan: { running: false, scanned: 10, last_finished: "2026-11-30T14:05:09" } };
  const rows = Object.fromEntries(debugRows(info, { ...ctx, connected: false }).map(([k, v]) => [k, nb(v)]));
  assertEq(rows["Соединение"], "потеряно");
  assertEq(rows["Скан"], "не идёт; последний закончился: 14:05:09 (30.11.2026)");
  assertEq(rows["Применение"], "идёт");
  assertEq(rows["Прерванный запуск"], "есть, осталось 3 операции");
  assertEq(rows["Нераспределённых видимых"], "40");
  assertEq(rows["Версия схемы БД"], "2");
  const run = Object.fromEntries(debugRows({ ...info, scan: { running: true, scanned: 5000, last_finished: null }, pending_run: null }, ctx));
  assertEq(nb(run["Скан"]), "идёт, просмотрено 5 000");
  assertEq(run["Прерванный запуск"], "нет");
  assertEq(debugRows({ ...info, scan: { running: false, last_finished: null } }, ctx)[1][1], "не идёт; последний закончился: ещё не заканчивался");
});

const top = () => [...document.querySelectorAll(".modal-backdrop.open")].pop();

test("help: без панели «Отладка» и «Выключить», без строки про Настройки", async () => {
  const root = document.createElement("div");
  document.body.appendChild(root);
  const help = createHelp({ overlayRoot: root });
  const p = help.open();
  await until(() => top() && top().querySelector(".modal.help"), "справка");
  assertEq(top().querySelector(".help-debug"), null);
  assertEq(top().querySelector(".help-debug-btn"), null);
  assertEq(top().querySelector(".help-shutdown"), null);
  assertEq(top().querySelector(".help-note"), null);
  assertEq(top().textContent.includes("Отладка и выключение"), false);
  top().querySelector(".help-close").click();
  await p;
  root.remove();
});

test("errors: ошибка страницы и серверная в одном формате и порядке через границу минуты", () => {
  assertEq(localIso(new Date(2026, 11, 7, 9, 5, 3)), "2026-12-07T09:05:03");
  addPageError("страница", null, new Date(2026, 11, 7, 10, 0, 1));
  const page = pageErrorItems();
  assertEq(page[0].at, "2026-12-07T10:00:01");
  const server = [
    { at: "2026-12-07T10:00:02", source: "скан", message: "позже", path: null },
    { at: "2026-12-07T09:59:59", source: "скан", message: "раньше", path: null },
  ];
  assertEq(mergeErrors(server, page).map((x) => x.message), ["позже", "страница", "раньше"]);
});
