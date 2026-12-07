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
import { createHelp, addPageError } from "./help.js";
import { createSettings } from "./settings.js";
import { getPrefs, onPrefs, migrateTheme } from "./prefs.js";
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

window.addEventListener("error", (e) => {
  addPageError(e.message || String(e.error), e.filename ? `${e.filename}:${e.lineno || 0}` : null);
  showFatal("Ошибка: " + (e.message || e.error));
});
window.addEventListener("unhandledrejection", (e) => {
  const text = e.reason && e.reason.message ? e.reason.message : String(e.reason);
  addPageError(text);
  showFatal("Ошибка: " + text);
});

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme === "light" ? "light" : "dark";
}
function applyFont(scale) {
  document.documentElement.style.setProperty("--fs", String(scale / 100));
}
applyTheme(getPrefs().theme);
applyFont(getPrefs().fontScale);
onPrefs((p) => {
  applyTheme(p.theme);
  applyFont(p.fontScale);
});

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
  autoConvert: () => getPrefs().autoConvert,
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
const help = createHelp({ overlayRoot: document.getElementById("overlay-root") });
const settings = createSettings({ store, conn, overlayRoot: document.getElementById("overlay-root") });
document.getElementById("settings-btn").addEventListener("click", () => settings.open());
document.getElementById("help-btn").addEventListener("click", () => help.open());
blockNativeDrag({
  onExternal: () => showToast("Файлы из Проводника сюда не перетаскиваются: папка-источник добавляется кнопкой «+ Источник»",
    document.getElementById("overlay-root"), 5000, "info"),
});
window.__app = { store, conn, camera, canvas, selection, sidebar, dnd, quiz, apply, props, help, settings };

let everConnected = false;
conn.on("snapshot", (m) => {
  everConnected = true;
  clearFatal();
  store.applySnapshot(m);
  migrateTheme(store.settings().theme); // тема живёт в браузере; серверное значение нужно только первому запуску
});
conn.on("patch", (m) => store.applyPatch(m));
conn.on("scan_progress", (m) => store.setScan({ running: m.running, scanned: m.scanned }));
conn.on("close", () => {
  showFatal(everConnected ? "Соединение потеряно, переподключаюсь…" : "Не удалось подключиться к серверу");
});
// сервер сменил базу (сброс, переключение, откат) и разослал reload: состояние страницы устарело, грузим заново
conn.on("reload", () => location.reload());
conn.on("fatal", (m) => showFatal("Ошибка: " + m.message));

store.subscribe(() => {
  // файлы, исчезнувшие из store (скан), снимаются с выделения
  if (selection.size() && selection.ids().some((id) => !store.file(id))) selection.set(selection.ids().filter((id) => store.file(id)));
  if (selection.anchor() !== null && !store.file(selection.anchor())) selection.setAnchor(null);
});
