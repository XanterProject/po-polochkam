// Настройки интерфейса в localStorage["sorter.prefs"]: {theme, randomGroupColor, autoConvert, fontScale}.
import { COLORS } from "./modal.js";

export const PREFS_KEY = "sorter.prefs";
export const DEFAULT_PREFS = { theme: "dark", randomGroupColor: false, autoConvert: false, fontScale: 100 };
export const FONT_SCALES = [90, 100, 115, 130];

const subs = new Set();

function read() {
  try {
    return localStorage.getItem(PREFS_KEY);
  } catch {
    return null;
  }
}

function clean(raw) {
  const o = raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
  return {
    theme: o.theme === "light" || o.theme === "dark" ? o.theme : DEFAULT_PREFS.theme,
    randomGroupColor: typeof o.randomGroupColor === "boolean" ? o.randomGroupColor : DEFAULT_PREFS.randomGroupColor,
    autoConvert: typeof o.autoConvert === "boolean" ? o.autoConvert : DEFAULT_PREFS.autoConvert,
    fontScale: FONT_SCALES.includes(o.fontScale) ? o.fontScale : DEFAULT_PREFS.fontScale,
  };
}

// Повреждённый/чужой JSON и неизвестные значения — по умолчанию, по полям.
export function getPrefs() {
  const s = read();
  if (s === null) return { ...DEFAULT_PREFS };
  try {
    return clean(JSON.parse(s));
  } catch {
    return { ...DEFAULT_PREFS };
  }
}

export function setPrefs(patch) {
  const next = clean({ ...getPrefs(), ...(patch || {}) });
  try {
    localStorage.setItem(PREFS_KEY, JSON.stringify(next));
  } catch {
    /* хранилище недоступно — настройки живут до перезагрузки только в подписчиках */
  }
  for (const fn of [...subs]) fn(next);
  return next;
}

export function onPrefs(cb) {
  subs.add(cb);
  return () => subs.delete(cb);
}

// Первый запуск без записи: тема берётся из прежней серверной настройки (один раз).
export function migrateTheme(serverTheme) {
  if (read() !== null) return false;
  if (serverTheme !== "light" && serverTheme !== "dark") return false;
  setPrefs({ theme: serverTheme });
  return true;
}

// Случайный цвет из палитры выбора цвета группы или null (выключено).
export function newGroupColor(rand = Math.random) {
  if (!getPrefs().randomGroupColor) return null;
  return COLORS[Math.min(COLORS.length - 1, Math.floor(rand() * COLORS.length))];
}
