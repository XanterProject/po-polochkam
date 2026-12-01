import { test, assertEq } from "./harness.js";
import { HELP_SECTIONS, debugRows, createHelp, SHUTDOWN_TEXT } from "../help.js";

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
  for (const need of ["нераскрытая папка", "раскрытая папка обрабатывается по своему содержимому", "опустевшая", "Esc", "Пустая группа"]) {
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

function mk(answers = {}) {
  const log = [];
  const root = document.createElement("div");
  document.body.appendChild(root);
  let stopped = 0;
  const conn = {
    send: (type, payload = {}) => {
      log.push(type);
      if (answers[type]) return answers[type](payload);
      return Promise.resolve({ type: "ack" });
    },
    isReady: () => true,
    stop: () => stopped++,
  };
  const store = { files: () => [1, 2, 3], unsortedVisibleCount: () => 1, scan: () => ({ running: false, scanned: 0 }) };
  const help = createHelp({ store, conn, overlayRoot: root });
  return { help, log, root, stopped: () => stopped, done: () => root.remove() };
}
const top = () => [...document.querySelectorAll(".modal-backdrop.open")].pop();
const q = (sel) => (top() ? top().querySelector(sel) : null);

test("help: окно, панель «Отладка» запрашивает debug.info", async () => {
  const t = mk({ "debug.info": () => Promise.resolve({ type: "debug", schema_version: 2, applying: false, pending_run: null,
    scan: { running: false, scanned: 0, last_finished: null } }) });
  const p = t.help.open();
  await until(() => q(".modal.help"), "справка");
  assertEq(q(".help-debug").hidden, true);
  assertEq(q(".help-section") !== null, true);
  q(".help-debug-btn").click();
  assertEq(q(".help-debug").hidden, false);
  await until(() => nb(q(".help-debug-grid").textContent).includes("Версия схемы БД2"), "данные");
  assertEq(t.log, ["debug.info"]);
  q(".help-debug-btn").click(); // свернуть
  assertEq(q(".help-debug").hidden, true);
  q(".help-close").click();
  await p;
  t.done();
});

test("help: «Выключить программу» — danger-подтверждение, app.shutdown, экран, conn.stop", async () => {
  const t = mk();
  const p = t.help.open();
  await until(() => q(".modal.help"), "справка");
  q(".help-debug-btn").click();
  q(".help-shutdown").click();
  await until(() => q(".modal.danger"), "подтверждение");
  q(".modal.danger .modal-cancel").click(); // отказ
  await until(() => !document.querySelector(".modal.danger"), "окно подтверждения закрыто");
  assertEq(t.log.includes("app.shutdown"), false);
  assertEq(t.stopped(), 0);
  q(".help-shutdown").click();
  await until(() => q(".modal.danger"), "подтверждение 2");
  q(".modal.danger .modal-ok").click();
  await until(() => t.root.querySelector("#shutdown-screen"), "экран выключения");
  assertEq(t.root.querySelector("#shutdown-screen").textContent, SHUTDOWN_TEXT);
  assertEq(t.log.includes("app.shutdown"), true);
  assertEq(t.stopped(), 1);
  await p;
  t.root.querySelector("#shutdown-screen").remove();
  t.done();
});

test("help: отказ сервера в выключении (идёт применение) — тост, экрана нет", async () => {
  const t = mk({ "app.shutdown": () => Promise.reject(new Error("Идёт применение")) });
  const p = t.help.open();
  await until(() => q(".modal.help"), "справка");
  q(".help-debug-btn").click();
  q(".help-shutdown").click();
  await until(() => q(".modal.danger"), "подтверждение");
  q(".modal.danger .modal-ok").click();
  await until(() => t.root.querySelector(".toast"), "тост");
  assertEq(t.root.querySelector(".toast").textContent, "Идёт применение");
  assertEq(!!t.root.querySelector("#shutdown-screen"), false);
  assertEq(t.stopped(), 0);
  q(".help-close").click();
  await p;
  t.done();
});
