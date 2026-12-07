// Поток применения на поддельном соединении: токен плана, сбои, разрыв, возобновление/отказ.
import { test, assertEq } from "./harness.js";
import { createApply, reportText, resumeText, removeSourceText, progressText, PLAN_CHANGED, PENDING_HINT, ABANDON_TEXT, CONN_LOST_APPLY } from "../apply.js";

const tick = (ms = 10) => new Promise((r) => setTimeout(r, ms));
async function until(fn, what) {
  for (let i = 0; i < 200; i++) {
    if (fn()) return;
    await tick();
  }
  throw new Error("не дождались: " + what);
}
const $ = (sel) => document.querySelector(sel);
let base = 0;
const SUMMARY = (moves) => ({ moves, to_trash: 0, to_unsorted: 0, links: 0, rmdirs: 0 });

function mkApp(send, files = [], scanFn = () => ({ running: false, scanned: 0 }), subs = []) {
  base = opens().length;
  const mk = (id) => {
    const d = document.createElement("div");
    d.id = id;
    document.body.appendChild(d);
    return d;
  };
  const toolbarEl = mk("ap-toolbar");
  const scanEl = mk("ap-scan");
  const overlayRoot = mk("ap-overlay");
  const handlers = {};
  const log = [];
  const emit = (t, m) => (handlers[t] || []).forEach((f) => f(m));
  const conn = {
    send: (type, payload = {}) => {
      log.push([type, payload]);
      return send(type, payload, emit);
    },
    on: (t, fn) => (handlers[t] = handlers[t] || []).push(fn),
  };
  const settings = { destination: "D:/out", sources: ["D:/src"], scan_interval_min: 10 };
  const store = { settings: () => settings, files: () => files, scan: scanFn, subscribe(fn) { subs.push(fn); return () => subs.splice(subs.indexOf(fn), 1); } };
  createApply({ store, conn, toolbarEl, scanEl, overlayRoot });
  return { emit, log, overlayRoot, done: () => [toolbarEl, scanEl, overlayRoot].forEach((e) => e.remove()) };
}
const opens = () => [...document.querySelectorAll(".modal-backdrop.open")];
const top = () => opens().pop();
const q = (sel) => (top() ? top().querySelector(sel) : null);
const modalText = () => (q(".modal-text") || {}).textContent;
const okSend = (type, payload, emit) => {
  if (type === "apply.preview") setTimeout(() => emit("apply_preview", { summary: SUMMARY(1), token: "t1" }), 0);
  if (type.startsWith("bases.")) return Promise.reject(new Error("Недоступно")); // сервер без баз: вопроса о сбросе нет
  return Promise.resolve({});
};

async function startAndConfirm() {
  $(".tb-apply").click();
  await until(() => (modalText() || "").startsWith("Будет перемещено"), "окно подтверждения");
  q(".modal-ok").click();
  await until(() => $(".apply-overlay"), "индикатор применения");
}

test("reportText: раздельные счётчики", () => {
  assertEq(reportText({ moved: 12500, moved_dirs: 4, links: 2, removed_dirs: ["a", "b", "c"] }).replace(/\s/g, " "),
    "Перемещено файлов: 12 500, папок: 4, ярлыков: 2, удалено папок: 3");
  assertEq(reportText({ moved: 1, links: 0 }), "Перемещено файлов: 1, папок: 0, ярлыков: 0, удалено папок: 0");
  assertEq(reportText({ moved: 1, links: 0, renamed: 2 }), "Перемещено файлов: 1, папок: 0, ярлыков: 0, удалено папок: 0, переименовано: 2");
});

test("apply: run уходит с токеном предпросмотра", async () => {
  const app = mkApp(okSend);
  await startAndConfirm();
  assertEq(app.log.map((l) => l[0]), ["apply.preview", "apply.run"]);
  assertEq(app.log[1][1], { token: "t1" });
  app.emit("apply_result", { done: 1, failed: [], removed_dirs: [], moved: 1, links: 0 });
  await until(() => q(".report-done"), "отчёт");
  q(".modal-ok").click();
  app.done();
});

test("apply: разрыв соединения во время применения снимает индикатор и объясняет", async () => {
  const app = mkApp(okSend);
  await startAndConfirm();
  app.emit("close", {});
  assertEq(!!$(".apply-overlay"), false);
  assertEq(app.overlayRoot.querySelector(".toast").textContent, CONN_LOST_APPLY);
  assertEq($(".tb-apply").disabled, false);
  app.done();
});

test("apply: apply_result с error снимает индикатор и показывает причину в отчёте", async () => {
  const app = mkApp(okSend);
  await startAndConfirm();
  app.emit("apply_result", { done: 0, failed: [], removed_dirs: [], moved: 0, links: 0, error: "Ошибка применения: сбой диска" });
  await until(() => q(".report-error"), "ошибка в отчёте");
  assertEq(!!$(".apply-overlay"), false);
  assertEq(q(".report-error").textContent, "Ошибка применения: сбой диска");
  q(".modal-ok").click();
  app.done();
});

test("apply: «План изменился» -> автоматический повторный предпросмотр и новое подтверждение", async () => {
  let runs = 0;
  let previews = 0;
  const app = mkApp((type, payload, emit) => {
    if (type === "apply.preview") {
      const n = ++previews;
      setTimeout(() => emit("apply_preview", { summary: SUMMARY(n === 1 ? 1 : 2), token: "t" + n }), 0);
    }
    if (type === "apply.run" && ++runs === 1) return Promise.reject(new Error(PLAN_CHANGED));
    return Promise.resolve({});
  });
  $(".tb-apply").click();
  await until(() => (modalText() || "").startsWith("Будет перемещено"), "первое подтверждение");
  q(".modal-ok").click();
  await until(() => (modalText() || "").includes("перемещено 2 файла"), "второе подтверждение с новыми числами");
  assertEq(app.log.map((l) => l[0]), ["apply.preview", "apply.run", "apply.preview"]);
  assertEq(!!$(".apply-overlay"), false);
  q(".modal-cancel").click();
  await until(() => opens().length <= base, "закрыто");
  app.done();
});

test("apply: разрыв во время предпросмотра не оставляет кнопку заблокированной", async () => {
  const app = mkApp(() => Promise.resolve({}));
  $(".tb-apply").click();
  await tick(30);
  assertEq($(".tb-apply").disabled, true);
  app.emit("close", {});
  await until(() => !$(".tb-apply").disabled, "кнопка снова доступна");
  assertEq(!!app.overlayRoot.querySelector(".toast"), true);
  app.done();
});

test("resume: отказ -> второе подтверждение; «Назад» ничего не делает, «Применить» заблокирована", async () => {
  const app = mkApp(() => Promise.resolve({}));
  app.emit("resume_available", { run_id: 7, remaining: 3 });
  await until(() => modalText() === resumeText(3), "вопрос о возобновлении");
  assertEq(modalText(), resumeText(3));
  q(".modal-cancel").click();
  await until(() => modalText() === ABANDON_TEXT, "подтверждение отмены");
  assertEq(!!q(".modal.danger"), true);
  q(".modal-cancel").click();
  await until(() => opens().length <= base, "закрыто");
  assertEq(app.log.length, 0);
  assertEq($(".tb-apply").disabled, true);
  assertEq($(".tb-apply").title, PENDING_HINT);
  app.done();
});

test("resume: отказ и подтверждение отмены -> apply.abandon, «Применить» снова доступна", async () => {
  const app = mkApp(() => Promise.resolve({}));
  app.emit("resume_available", { run_id: 7, remaining: 1 });
  await until(() => modalText() === resumeText(1), "вопрос");
  q(".modal-cancel").click();
  await until(() => modalText() === ABANDON_TEXT, "подтверждение отмены");
  q(".modal-ok").click();
  await until(() => app.log.length === 1 && opens().length <= base, "apply.abandon отправлен");
  assertEq(app.log[0], ["apply.abandon", { run_id: 7 }]);
  await until(() => !$(".tb-apply").disabled, "кнопка доступна");
  assertEq($(".tb-apply").title, "");
  app.done();
});

test("источник: × спрашивает подтверждение с числом разложенных файлов; «Отмена» ничего не шлёт", async () => {
  const files = [
    { path: "D:/src/a.txt", group_id: 1, tags: [] },
    { path: "D:/src/b.txt", group_id: null, tags: [2] },
    { path: "D:/src/c.txt", group_id: null, tags: [] },
  ];
  const app = mkApp(() => Promise.resolve({}), files);
  $(".src-chip .chip-x").click();
  await until(() => modalText() === removeSourceText("D:/src", 2), "подтверждение удаления источника");
  assertEq(!!q(".modal.danger"), true);
  q(".modal-cancel").click();
  await until(() => opens().length <= base, "закрыто");
  assertEq(app.log.length, 0);
  $(".src-chip .chip-x").click();
  await until(() => modalText() === removeSourceText("D:/src", 2), "подтверждение (2)");
  q(".modal-ok").click();
  await until(() => app.log.length === 1, "settings.set отправлен");
  assertEq(app.log[0], ["settings.set", { sources: [] }]);
  app.done();
});

test("источник без разложенных файлов: всё равно простое подтверждение", async () => {
  const app = mkApp(() => Promise.resolve({}));
  $(".src-chip .chip-x").click();
  await until(() => modalText() === "Убрать источник „D:/src“?", "простое подтверждение");
  q(".modal-cancel").click();
  await until(() => opens().length <= base, "закрыто");
  assertEq(app.log.length, 0);
  app.done();
});

test("apply_progress обновляет текст блокирующего индикатора", async () => {
  const app = mkApp(okSend);
  await startAndConfirm();
  app.emit("apply_progress", { done: 3, total: 10 });
  assertEq($(".apply-overlay-text").textContent, progressText(3, 10));
  app.emit("apply_result", { done: 10, failed: [], removed_dirs: [], moved: 10, links: 0 });
  await until(() => q(".report-done"), "отчёт");
  q(".modal-ok").click();
  app.done();
});

test("apply_result не из этой вкладки: отчёт не открывается, только уведомление", async () => {
  const app = mkApp(() => Promise.resolve({}));
  app.emit("apply_result", { done: 1, failed: [], removed_dirs: [], moved: 1, links: 0 });
  assertEq(opens().length, base);
  assertEq(app.overlayRoot.querySelector(".toast.info").textContent, "Применение выполнено в другой вкладке");
  app.done();
});

const RESET_Q = "Готово. Сбросить разметку (базу)? Копия будет сохранена.";
const basesSend = (type, payload, emit) => {
  if (type === "apply.preview") setTimeout(() => emit("apply_preview", { summary: SUMMARY(1), token: "t1" }), 0);
  return Promise.resolve({});
};

test("apply: после чистого отчёта — вопрос про сброс; «Сбросить» шлёт bases.reset", async () => {
  const app = mkApp(basesSend);
  await startAndConfirm();
  app.emit("apply_result", { done: 1, failed: [], removed_dirs: [], moved: 1, links: 0 });
  await until(() => q(".report-done"), "отчёт");
  q(".modal-ok").click();
  await until(() => modalText() === RESET_Q, "вопрос про сброс");
  assertEq([...top().querySelectorAll("button")].map((b) => b.textContent), ["Остаться", "Сбросить"]);
  q(".modal-ok").click();
  await until(() => app.log.some((l) => l[0] === "bases.reset"), "bases.reset");
  app.done();
});

test("apply: «Остаться» закрывает вопрос без сброса; с ошибками вопроса нет", async () => {
  const app = mkApp(basesSend);
  await startAndConfirm();
  app.emit("apply_result", { done: 1, failed: [], removed_dirs: [], moved: 1, links: 0 });
  await until(() => q(".report-done"), "отчёт");
  q(".modal-ok").click();
  await until(() => modalText() === RESET_Q, "вопрос про сброс");
  q(".modal-cancel").click();
  await tick(400);
  assertEq(opens().length, base);
  assertEq(app.log.some((l) => l[0] === "bases.reset"), false);
  app.done();

  const app2 = mkApp(basesSend);
  await startAndConfirm();
  app2.emit("apply_result", { done: 1, failed: [{ src: "a", dst: "b", error: "x" }], removed_dirs: [], moved: 1, links: 0 });
  await until(() => q(".report-failed"), "отчёт с ошибкой");
  q(".modal-ok").click();
  await tick(400);
  assertEq(opens().length, base);
  assertEq(app2.log.some((l) => l[0] === "bases.list"), false);
  app2.done();
});

test("apply: сброс после «Применить» при идущем скане ждёт его конца и повторяется", async () => {
  let running = false; // перед «Применить» скана нет; его запрашивает само применение
  const subs = [];
  let resets = 0;
  const send = (type, payload, emit) => {
    if (type === "bases.reset") {
      resets++;
      return running ? Promise.reject(new Error("Идёт сканирование, подождите")) : Promise.resolve({});
    }
    return basesSend(type, payload, emit);
  };
  const app = mkApp(send, [], () => ({ running, scanned: 0 }), subs);
  await startAndConfirm();
  running = true;
  app.emit("apply_result", { done: 1, failed: [], removed_dirs: [], moved: 1, links: 0 });
  await until(() => q(".report-done"), "отчёт");
  q(".modal-ok").click();
  await until(() => modalText() === RESET_Q, "вопрос про сброс");
  q(".modal-ok").click();
  await until(() => resets === 1, "первая попытка");
  await until(() => app.overlayRoot.querySelector(".toast") && app.overlayRoot.querySelector(".toast").textContent.includes("Сброс после окончания сканирования"), "тост");
  await tick(100);
  assertEq(resets, 1);
  running = false;
  subs.slice().forEach((f) => f());
  await until(() => resets === 2, "повтор после конца скана");
  app.done();
});
