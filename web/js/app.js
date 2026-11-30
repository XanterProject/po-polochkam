import { connect } from "./ws.js";
import { createStore } from "./store.js";
import { createCamera } from "./camera.js";
import { createCanvas } from "./canvas.js";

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

function renderScan(scan) {
  const el = document.getElementById("scan-indicator");
  el.textContent = scan.running ? `Сканирование… ${scan.scanned}` : "";
  el.classList.toggle("active", !!scan.running);
}

const store = createStore();
const conn = connect();
const camera = createCamera({ x: 0, y: 0, zoom: 1 });
const canvas = createCanvas(document.getElementById("canvas"), store, camera, conn);
window.__app = { store, conn, camera, canvas };

let everConnected = false;
conn.on("snapshot", (m) => {
  everConnected = true;
  clearFatal();
  store.applySnapshot(m);
});
conn.on("patch", (m) => store.applyPatch(m));
conn.on("scan_progress", (m) => store.setScan({ running: m.running, scanned: m.scanned }));
conn.on("error", (m) => {
  if (m.req === undefined) console.warn("Ошибка сервера:", m.message);
});
conn.on("close", () => {
  showFatal(everConnected ? "Соединение потеряно, переподключаюсь…" : "Не удалось подключиться к серверу");
});
conn.on("fatal", (m) => showFatal("Ошибка: " + m.message));

store.subscribe(() => {
  applyTheme(store.settings().theme);
  renderScan(store.scan());
  document.getElementById("unsorted-count").textContent = String(store.unsorted().length);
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
const sb = document.getElementById("sidebar");
document.getElementById("sidebar-toggle").addEventListener("click", () => {
  const c = sb.classList.toggle("collapsed");
  document.getElementById("sidebar-toggle").setAttribute("aria-expanded", String(!c));
});
