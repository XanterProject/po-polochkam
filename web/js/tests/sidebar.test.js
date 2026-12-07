import { test, assertEq } from "./harness.js";
import { createStore } from "../store.js";
import { createSelection } from "../selection.js";
import { createSidebar, visibleRange, filesWord, itemsWord, ROW_H, rootLabel } from "../sidebar.js";

const SRC = "C:\\src";
const frames = () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
const item = (id, name, parent_id = null, extra = {}) => ({
  id, path: SRC + "\\" + name, source_root: SRC, rel_path: name, name, ext: "", size: 1, mtime_ns: 1,
  group_id: null, tags: [], kind: "file", parent_id, loaded: false, x: null, y: null, ...extra,
});
const dir = (id, name, parent_id = null, extra = {}) => item(id, name, parent_id, { kind: "dir", ...extra });
const pdf = (id, name, parent_id = null, extra = {}) => item(id, name, parent_id, { ext: ".pdf", ...extra });

// fetchTree: id папки -> дети, которых «читает сервер» (патч приходит после ack, как в настоящем протоколе)
function setup(files, { fetchTree = {}, fail = {}, hold = false, highlightMs = 2000 } = {}) {
  const host = document.createElement("div");
  host.innerHTML = '<aside id="sidebar"><button id="sidebar-toggle"><span id="unsorted-count"></span></button>' +
    '<div id="sidebar-body"><div id="unsorted-list" style="height:300px;overflow:auto"></div></div></aside><div id="overlay-root"></div>';
  document.body.appendChild(host);
  const root = { getElementById: (id) => host.querySelector("#" + id) };
  const store = createStore();
  store.applySnapshot({ settings: { sources: [SRC] }, groups: [], files, tags: [], links: [], scan: { running: false, scanned: 0 } });
  const calls = [];
  const handlers = {};
  const releases = [];
  const conn = {
    send(type, payload) {
      calls.push([type, payload]);
      const req = calls.length;
      const p = new Promise((resolve, reject) => {
        const go = () => {
          if (fail[payload.file_id]) return reject(new Error(fail[payload.file_id]));
          resolve({});
          const kids = fetchTree[payload.file_id] || [];
          setTimeout(() => store.applyPatch({ upsert: { files: [{ ...store.file(payload.file_id), loaded: true }, ...kids] } }), 0);
        };
        if (hold) releases.push(go);
        else setTimeout(go, 0);
      });
      p.req = req;
      return p;
    },
    on: (t, fn) => ((handlers[t] ||= []).push(fn), () => {}),
  };
  const selection = createSelection();
  const sb = createSidebar({ store, selection, conn, root, highlightMs });
  const q = (s) => host.querySelector(s);
  const rowByName = (name) => [...host.querySelectorAll(".vl-row")].find((r) => r.querySelector(".row-name").textContent === name);
  const names = () => [...host.querySelectorAll(".vl-row")].sort((a, b) => a.dataset.index - b.dataset.index).map((r) => r.querySelector(".row-name").textContent);
  return { host, store, sb, conn, calls, handlers, releases, selection, q, rowByName, names, done: () => host.remove() };
}

test("visibleRange covers the viewport with overscan and clamps", () => {
  assertEq(ROW_H, 28);
  assertEq(visibleRange(0, 280, 1000, 28, 2), [0, 12]);
  assertEq(visibleRange(2800, 280, 1000, 28, 2), [98, 112]);
  assertEq(visibleRange(0, 280, 5, 28, 2), [0, 5]);
  assertEq(visibleRange(0, 280, 0, 28, 2), [0, 0]);
});

test("filesWord / itemsWord pluralise in Russian", () => {
  assertEq([1, 2, 5, 11, 21, 22, 25].map(filesWord), ["1 файл", "2 файла", "5 файлов", "11 файлов", "21 файл", "22 файла", "25 файлов"]);
  assertEq([1, 3, 12, 101].map(itemsWord), ["1 элемент", "3 элемента", "12 элементов", "101 элемент"]);
});

test("row ext follows the display name of a renamed file", async () => {
  const t = setup([pdf(1, "a.txt", null, { ext: "txt", new_name: "a.pdf" })]);
  assertEq(t.rowByName("a.pdf").querySelector(".row-ext").textContent, "PDF");
  t.done();
});

test("tree from flat data: root, folders first, ext badge, placed hidden, survivors under root", async () => {
  const t = setup([
    pdf(1, "b.pdf"), dir(2, "Папка"), pdf(3, "a.pdf", null, { rel_path: "Пропавшая\\a.pdf" }),
    pdf(4, "placed.pdf", null, { group_id: 7 }), dir(5, "Разложена", null, { x: 1, y: 2 }),
  ]);
  assertEq(t.names(), [SRC, "Папка", "a.pdf", "b.pdf"]);
  assertEq(t.sb.nodes().map((n) => n.kind), ["root", "dir", "file", "file"]);
  assertEq(t.rowByName("b.pdf").querySelector(".row-ext").textContent, "PDF");
  assertEq(t.rowByName("Папка").querySelector(".row-arrow").textContent, "▸");
  assertEq(t.rowByName("Папка").dataset.kind, "dir");
  assertEq(t.rowByName(SRC).dataset.id, undefined); // источник не выделяется и не перетаскивается
  assertEq(t.q(".unsorted-counter").textContent, "3 элемента");
  assertEq(t.q("#unsorted-count").textContent, "3");
  t.done();
});

test("expanding an unloaded folder sends tree.expand, shows spinner, then children", async () => {
  const t = setup([dir(1, "Д")], { hold: true, fetchTree: { 1: [pdf(10, "x.pdf", 1), dir(11, "Вложенная", 1)] } });
  t.rowByName("Д").querySelector(".row-arrow").click();
  assertEq(t.calls, [["tree.expand", { file_id: 1 }]]);
  await frames();
  const arrow = t.rowByName("Д").querySelector(".row-arrow");
  assertEq(arrow.classList.contains("spin"), true);
  t.rowByName("Д").querySelector(".row-arrow").click(); // повторный клик не шлёт второй запрос
  assertEq(t.calls.length, 1);
  t.releases[0]();
  await new Promise((r) => setTimeout(r, 30));
  await frames();
  assertEq(t.names(), [SRC, "Д", "Вложенная", "x.pdf"]);
  assertEq(t.rowByName("Д").querySelector(".row-arrow").textContent, "▾");
  assertEq(t.rowByName("x.pdf").style.paddingLeft, "36px");
  t.done();
});

test("loaded folder collapses and expands locally without sending", async () => {
  const t = setup([dir(1, "Д", null, { loaded: true }), pdf(2, "в.pdf", 1)]);
  t.rowByName("Д").querySelector(".row-arrow").click();
  await frames();
  assertEq(t.calls, []);
  assertEq(t.names(), [SRC, "Д", "в.pdf"]);
  t.rowByName("Д").querySelector(".row-arrow").click();
  await frames();
  assertEq(t.names(), [SRC, "Д"]);
  // источник сворачивается кликом по строке
  t.rowByName(SRC).click();
  await frames();
  assertEq(t.names(), [SRC]);
  t.done();
});

test("empty loaded folder shows (пусто); all-placed children count as empty", async () => {
  const t = setup([dir(1, "Пустая", null, { loaded: true }), dir(2, "Всё разложено", null, { loaded: true }), pdf(3, "z.pdf", 2, { group_id: 4 })]);
  t.rowByName("Пустая").querySelector(".row-arrow").click();
  t.rowByName("Всё разложено").querySelector(".row-arrow").click();
  await frames();
  assertEq(t.names(), [SRC, "Всё разложено", "(пусто)", "Пустая", "(пусто)"]);
  assertEq(t.sb.ids(), [2, 1]); // «(пусто)» не выбирается
  t.done();
});

test("expand_wait shows the waiting text on the row; error gives a toast and clears the spinner", async () => {
  const t = setup([dir(1, "Д"), dir(2, "Недоступна")], { hold: true, fail: { 2: "Не удалось открыть папку: нет доступа" } });
  t.rowByName("Д").querySelector(".row-arrow").click();
  t.rowByName("Недоступна").querySelector(".row-arrow").click();
  t.handlers.expand_wait.forEach((fn) => fn({ req: t.calls.findIndex((c) => c[1].file_id === 1) + 1 }));
  await frames();
  assertEq(t.rowByName("Д").querySelector(".row-ext").textContent, "Ждём окончания сканирования…");
  assertEq(t.rowByName("Недоступна").querySelector(".row-ext").textContent, "");
  t.releases[1](); // ошибка для второй папки
  await new Promise((r) => setTimeout(r, 20));
  await frames();
  assertEq(t.host.querySelector("#overlay-root .toast").textContent.includes("нет доступа"), true);
  assertEq(t.rowByName("Недоступна").querySelector(".row-arrow").classList.contains("spin"), false);
  assertEq(t.rowByName("Недоступна").querySelector(".row-arrow").textContent, "▸");
  t.done();
});

test("search: only loaded levels, ancestors auto-expanded, hint shown", async () => {
  const t = setup([
    dir(1, "Альфа", null, { loaded: true }), pdf(2, "договор.pdf", 1), pdf(3, "прочее.pdf", 1),
    dir(4, "Бета", null, { loaded: false }), pdf(5, "договор-в-бете.pdf", 4), pdf(6, "договор верх.pdf"),
  ]);
  assertEq(t.q(".unsorted-hint").textContent, "Ищет только в открытых папках");
  const s = t.q(".unsorted-search");
  s.value = "ДОГОВОР";
  s.dispatchEvent(new Event("input"));
  await frames();
  assertEq(t.names(), [SRC, "Альфа", "договор.pdf", "договор верх.pdf"]); // «Бета» не прочитана, её файл не ищется
  assertEq(t.q(".unsorted-counter").textContent.startsWith("3 из "), true);
  s.value = "нетТакого";
  s.dispatchEvent(new Event("input"));
  await frames();
  assertEq(t.names(), []);
  s.value = "";
  s.dispatchEvent(new Event("input"));
  await frames();
  assertEq(t.names(), [SRC, "Альфа", "Бета", "договор верх.pdf"]); // без запроса — прежнее раскрытие (свёрнуто)
  t.done();
});

test("shift range works over visible rows including folders", async () => {
  const t = setup([dir(1, "Д", null, { loaded: true }), pdf(2, "в.pdf", 1), pdf(3, "г.pdf")]);
  t.rowByName("Д").querySelector(".row-arrow").click();
  await frames();
  assertEq(t.sb.ids(), [1, 2, 3]);
  t.selection.range(t.sb.ids(), 1, 3);
  await frames();
  assertEq(t.selection.ids(), [1, 2, 3]);
  assertEq(t.rowByName("Д").classList.contains("selected"), true);
  t.done();
});

test("reveal expands unloaded ancestors one by one, scrolls and highlights, then clears", async () => {
  const files = [dir(1, "А"), pdf(9, "ещё.pdf"), dir(2, "Я-папка", 1), pdf(3, "цель.pdf", 2)];
  const t = setup(files, {
    highlightMs: 120,
    fetchTree: { 1: [...Array.from({ length: 60 }, (_, i) => dir(100 + i, "д" + String(i).padStart(2, "0"), 1))] },
  });
  const ok = await t.sb.reveal(3);
  assertEq(ok, true, "ok");
  assertEq(t.calls, [["tree.expand", { file_id: 1 }], ["tree.expand", { file_id: 2 }]]);
  const idx = t.sb.nodes().findIndex((n) => n.id === 3);
  assertEq(t.sb.nodes()[idx].depth, 3);
  const row = t.rowByName("цель.pdf");
  assertEq(row.classList.contains("reveal"), true, "highlight");
  assertEq(t.q("#unsorted-list").scrollTop > 0, true, "scroll"); // 60 папок выше вытеснили цель за экран — прокрутка к ней
  await new Promise((r) => setTimeout(r, 200));
  assertEq(t.rowByName("цель.pdf").classList.contains("reveal"), false);
  // уже раскрытый путь: второй reveal без запросов
  assertEq(await t.sb.reveal(3), true, "second");
  assertEq(t.calls.length, 2);
  t.done();
});

test("reveal fails for placed items and on expand error", async () => {
  const t = setup([dir(1, "А", null, { group_id: 5 }), pdf(2, "в-разложенной", 1), dir(3, "Б"), pdf(4, "в-б", 3)], { fail: { 3: "нет доступа" } });
  assertEq(await t.sb.reveal(2), false);
  assertEq(await t.sb.reveal(999), false);
  assertEq(await t.sb.reveal(4), false);
  assertEq(t.host.querySelector("#overlay-root .toast") !== null, true);
  t.done();
});

test("reused row refreshes text when a file with the same id is renamed", async () => {
  const t = setup([pdf(1, "old.pdf")]);
  t.store.applyPatch({ upsert: { files: [pdf(1, "new.pdf")] } });
  await frames();
  assertEq(t.rowByName("new.pdf") !== undefined, true);
  assertEq(t.rowByName("new.pdf").title, "new.pdf");
  t.done();
});

test("thousands of rows are virtualised", async () => {
  const t = setup(Array.from({ length: 3000 }, (_, i) => pdf(i + 1, "f" + String(i).padStart(4, "0"))));
  assertEq(t.host.querySelectorAll(".vl-row").length < 60, true);
  assertEq(t.q(".vl-inner").style.height, 3001 * ROW_H + "px");
  assertEq(t.q(".unsorted-counter").textContent, "3000 элементов");
  t.done();
});

test("renamed item: tree shows new name with ✎ (title = original), search uses the new name", async () => {
  const t = setup([pdf(1, "old.pdf", null, { new_name: "новое.pdf" }), pdf(2, "b.pdf")]);
  assertEq(t.names(), [SRC, "новое.pdf", "b.pdf"]); // ru: кириллица раньше латиницы
  const mark = t.rowByName("новое.pdf").querySelector(".rename-mark");
  assertEq(mark.hidden, false);
  assertEq(mark.textContent, "✎");
  assertEq(mark.title, "old.pdf");
  assertEq(t.rowByName("b.pdf").querySelector(".rename-mark").hidden, true);
  const s = t.q(".unsorted-search");
  s.value = "нов";
  s.dispatchEvent(new Event("input"));
  await frames();
  assertEq(t.names(), [SRC, "новое.pdf"]);
  // переименование сброшено — знак уходит
  s.value = "";
  s.dispatchEvent(new Event("input"));
  t.store.applyPatch({ upsert: { files: [pdf(1, "old.pdf", null, { new_name: null })] } });
  await frames();
  assertEq(t.rowByName("old.pdf").querySelector(".rename-mark").hidden, true);
  t.done();
});

test("converted folder is hidden in the tree until it gets an unplaced child", async () => {
  const t = setup([
    dir(1, "Преобразована", null, { loaded: true, converted_group_id: 5 }), pdf(2, "a.pdf", 1, { group_id: 5 }),
    dir(3, "Обычная"),
  ]);
  assertEq(t.names(), [SRC, "Обычная"]);
  t.store.applyPatch({ upsert: { files: [pdf(4, "новый.pdf", 1)] } });
  await frames();
  assertEq(t.names(), [SRC, "Обычная", "Преобразована"]);
  t.done();
});

test("sidebar: rootLabel подписывает «Не распределённое» назначения", () => {
  assertEq(rootLabel("D:\\out\\Не распределённое", "D:\\out"), "Не распределённое (в назначении)");
  assertEq(rootLabel("d:\\OUT\\не распределённое", "D:\\out\\"), "Не распределённое (в назначении)");
  assertEq(rootLabel("C:\\src", "D:\\out"), "C:\\src");
  assertEq(rootLabel("D:\\out\\Другое", "D:\\out"), "D:\\out\\Другое");
  assertEq(rootLabel("D:\\out\\Не распределённое", ""), "D:\\out\\Не распределённое");
});

