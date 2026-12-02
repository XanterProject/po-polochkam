import { connect } from "./ws.js";
import { createStore } from "./store.js";
import { createCamera } from "./camera.js";
import { createCanvas } from "./canvas.js";
import { createSelection, attachRubberBand, bindEscape, bindF2 } from "./selection.js";
import { createSidebar } from "./sidebar.js";
import { createDnd } from "./dnd.js";
import { attachContextMenus } from "./menu.js";
import { createTagsBar, attachChipDetach } from "./tagsbar.js";
import { createQuiz } from "./quiz.js";
import { createApply } from "./apply.js";
import { createProps } from "./props.js";
import { createHelp } from "./help.js";
import { blockNativeDrag } from "./nativedrag.js";
import { showToast } from "./toast.js";

function showFatal(text) {
  let el = document.getElementById("fatal-error");
  if (!el) {
    el = document.createElement("div");
    el.id = "fatal-error";
    el.setAttribute("role", "alert");
    document.body.appendChild(el);
  }
  el.textContent = text;
}
function clearFatal() {
  const el = document.getElementById("fatal-error");
  if (el) el.remove();
}

window.addEventListener("error", (e) => showFatal("Ошибка: " + (e.message || e.error)));
window.addEventListener("unhandledrejection", (e) =>
  showFatal("Ошибка: " + (e.reason && e.reason.message ? e.reason.message : e.reason)));

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme === "light" ? "light" : "dark";
  const b = document.getElementById("theme-toggle");
  if (b) b.textContent = theme === "light" ? "Тёмная тема" : "Светлая тема";
}

const store = createStore();
const conn = connect();
const camera = createCamera({ x: 0, y: 0, zoom: 1 });
const canvas = createCanvas(document.getElementById("canvas"), store, camera, conn);
const selection = createSelection();
const sidebar = createSidebar({ store, selection, conn, overlayRoot: document.getElementById("overlay-root") });
canvas.isSelected = (id) => selection.has(id);
canvas.onBackgroundClick = () => selection.clear();
const props = createProps({ store, conn, overlayRoot: document.getElementById("overlay-root") });
canvas.onOpenCard = (id) => props.open(id);
selection.onChange(() => canvas.render());
attachRubberBand({ el: document.getElementById("canvas"), canvas, camera, selection });
bindEscape(selection);
const dnd = createDnd({
  store, conn, selection, canvas, camera,
  canvasEl: document.getElementById("canvas"),
  listEl: document.getElementById("unsorted-list"),
  sidebarEl: document.getElementById("sidebar"),
  tagsEl: document.getElementById("tagsbar"),
  overlayRoot: document.getElementById("overlay-root"),
  listIds: sidebar.ids,
  // Заглушка до настроек (Task 6: prefs.get().autoConvert). Флаг window.__sorterTest — только для тестов.
  autoConvert: () => !!(window.__sorterTest && window.__sorterTest.autoConvert),
});
const menus = attachContextMenus({
  store, conn, selection, canvas, dnd, props, sidebar,
  canvasEl: document.getElementById("canvas"),
  listEl: document.getElementById("unsorted-list"),
  overlayRoot: document.getElementById("overlay-root"),
});
bindF2(selection, (id) => {
  const f = store.file(id);
  if (f) menus.actions.renameItem(f);
});
createTagsBar({ el: document.getElementById("tagsbar"), store, conn, overlayRoot: document.getElementById("overlay-root") });
attachChipDetach({ canvasEl: document.getElementById("canvas"), conn, overlayRoot: document.getElementById("overlay-root") });
const quiz = createQuiz({ store, conn, canvas, assignFiles: dnd.assignFiles, props, sidebar });
document.getElementById("quiz-btn").addEventListener("click", () => quiz.open());
const apply = createApply({
  store, conn,
  toolbarEl: document.getElementById("toolbar"),
  scanEl: document.getElementById("scan-indicator"),
  overlayRoot: document.getElementById("overlay-root"),
});
const help = createHelp({ store, conn, overlayRoot: document.getElementById("overlay-root") });
document.getElementById("help-btn").addEventListener("click", () => help.open());
blockNativeDrag({
  onExternal: () => showToast("Файлы из Проводника сюда не перетаскиваются: папка-источник добавляется кнопкой «+ Источник»",
    document.getElementById("overlay-root"), 5000, "info"),
});
window.__app = { store, conn, camera, canvas, selection, sidebar, dnd, quiz, apply, props, help };

let everConnected = false;
conn.on("snapshot", (m) => {
  everConnected = true;
  clearFatal();
  store.applySnapshot(m);
});
conn.on("patch", (m) => store.applyPatch(m));
conn.on("scan_progress", (m) => store.setScan({ running: m.running, scanned: m.scanned }));
conn.on("close", () => {
  showFatal(everConnected ? "Соединение потеряно, переподключаюсь…" : "Не удалось подключиться к серверу");
});
conn.on("fatal", (m) => showFatal("Ошибка: " + m.message));

store.subscribe(() => {
  applyTheme(store.settings().theme);
  // файлы, исчезнувшие из store (скан), снимаются с выделения
  if (selection.size() && selection.ids().some((id) => !store.file(id))) selection.set(selection.ids().filter((id) => store.file(id)));
  if (selection.anchor() !== null && !store.file(selection.anchor())) selection.setAnchor(null);
});

document.getElementById("theme-toggle").addEventListener("click", () => {
  const next = store.settings().theme === "light" ? "dark" : "light";
  const prev = store.settings().theme || "dark";
  store.applyPatch({ settings: { theme: next } }); // оптимистично, подписчик применит тему
  conn.send("settings.set", { theme: next }).catch((e) => {
    console.warn(e.message);
    store.applyPatch({ settings: { theme: prev } });
  });
});
