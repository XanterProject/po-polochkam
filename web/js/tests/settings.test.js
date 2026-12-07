import { test, assertEq } from "./harness.js";
import { createSettings, copyrightLine } from "../settings.js";
import { SHUTDOWN_TEXT } from "../help.js";
import { getPrefs, PREFS_KEY } from "../prefs.js";

const nb = (s) => s.replace(/\s/g, " ");
const tick = (ms = 10) => new Promise((r) => setTimeout(r, ms));
async function until(fn, what) {
  for (let i = 0; i < 200; i++) {
    if (fn()) return;
    await tick();
  }
  throw new Error("не дождались: " + what);
}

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
  const store = { settings: () => ({ scan_interval_min: 10 }), subscribe: () => () => {}, serverVersion: () => "1.1.0", files: () => [1, 2, 3], unsortedVisibleCount: () => 1, scan: () => ({ running: false, scanned: 0 }) };
  const help = createSettings({ store, conn, overlayRoot: root });
  return { help, log, root, stopped: () => stopped, done: () => root.remove() };
}
const top = () => [...document.querySelectorAll(".modal-backdrop.open")].pop();
const q = (sel) => (top() ? top().querySelector(sel) : null);

test("settings: окно, панель «Отладка» запрашивает debug.info", async () => {
  const t = mk({ "debug.info": () => Promise.resolve({ type: "debug", schema_version: 2, applying: false, pending_run: null,
    scan: { running: false, scanned: 0, last_finished: null } }) });
  const p = t.help.open();
  await until(() => q(".modal.settings"), "настройки");
  assertEq(q(".help-debug").hidden, true);
  assertEq(q(".settings-section") !== null, true);
  // «Выключить программу» — прямой пункт «Сервиса», не внутри панели «Отладка»
  const svc = [...top().querySelectorAll(".settings-section")].find((s) => s.textContent.includes("Сервис"));
  assertEq(q(".help-shutdown").parentElement, svc);
  assertEq(q(".help-debug").contains(q(".help-shutdown")), false);
  assertEq(q(".help-shutdown").offsetParent !== null, true);
  q(".help-debug-btn").click();
  assertEq(q(".help-debug").hidden, false);
  await until(() => nb(q(".help-debug-grid").textContent).includes("Версия схемы БД2"), "данные");
  assertEq(t.log, ["bases.list", "debug.info", "debug.errors"]); // раздел «Базы» запрашивает список при открытии
  q(".help-debug-btn").click(); // свернуть
  assertEq(q(".help-debug").hidden, true);
  q(".settings-close").click();
  await p;
  t.done();
});

test("settings: «Выключить программу» — danger-подтверждение, app.shutdown, экран, conn.stop", async () => {
  const t = mk();
  const p = t.help.open();
  await until(() => q(".modal.settings"), "настройки");
  q(".help-shutdown").click(); // прямо в разделе «Сервис», «Отладку» раскрывать не нужно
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

test("settings: отказ сервера в выключении (идёт применение) — тост, экрана нет", async () => {
  const t = mk({ "app.shutdown": () => Promise.reject(new Error("Идёт применение")) });
  const p = t.help.open();
  await until(() => q(".modal.settings"), "настройки");
  q(".help-shutdown").click(); // прямо в разделе «Сервис», «Отладку» раскрывать не нужно
  await until(() => q(".modal.danger"), "подтверждение");
  q(".modal.danger .modal-ok").click();
  await until(() => t.root.querySelector(".toast"), "тост");
  assertEq(t.root.querySelector(".toast").textContent, "Идёт применение");
  assertEq(!!t.root.querySelector("#shutdown-screen"), false);
  assertEq(t.stopped(), 0);
  q(".settings-close").click();
  await p;
  t.done();
});

test("settings: копирайт, тема и переключатели пишутся в prefs", async () => {
  localStorage.removeItem(PREFS_KEY);
  const t = mk();
  const p = t.help.open();
  await until(() => q(".modal.settings"), "настройки");
  assertEq(q(".settings-footer").textContent, "© 2026 XanterProject · MIT · версия 1.1.0");
  assertEq(copyrightLine("2.0"), "© 2026 XanterProject · MIT · версия 2.0");
  q(".settings-theme[value=light]").click();
  assertEq(getPrefs().theme, "light");
  q(".settings-random-color").click();
  q(".settings-auto-convert").click();
  assertEq(getPrefs(), { theme: "light", randomGroupColor: true, autoConvert: true, fontScale: 100 });
  q(".settings-close").click();
  await p;
  localStorage.removeItem(PREFS_KEY);
  t.done();
});

test("settings: интервал скана — в «Поведении», ввод шлёт settings.set", async () => {
  const sent = [];
  const t = mk({ "settings.set": (p) => { sent.push(p); return Promise.resolve({ type: "ack" }); } });
  const p = t.help.open();
  await until(() => q(".modal.settings"), "настройки");
  const iv = q(".scan-interval-input");
  assertEq(iv.value, "10");
  iv.value = "500";
  iv.dispatchEvent(new Event("change"));
  assertEq(iv.value, "120");
  assertEq(sent, [{ scan_interval_min: 120 }]);
  iv.value = "abc";
  iv.dispatchEvent(new Event("change"));
  assertEq(iv.value, "10");
  assertEq(sent.length, 1);
  q(".settings-close").click();
  await p;
  t.done();
});
