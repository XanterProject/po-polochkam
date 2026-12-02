import { test, assertEq } from "./harness.js";
import { getPrefs, setPrefs, onPrefs, migrateTheme, newGroupColor, PREFS_KEY } from "../prefs.js";
import { COLORS } from "../modal.js";

const DEF = { theme: "dark", randomGroupColor: false, autoConvert: false };
const reset = () => localStorage.removeItem(PREFS_KEY);

test("prefs: пусто, битый, чужой и частичный JSON -> значения по умолчанию по полям", () => {
  reset();
  assertEq(getPrefs(), DEF);
  localStorage.setItem(PREFS_KEY, "{oops");
  assertEq(getPrefs(), DEF);
  localStorage.setItem(PREFS_KEY, "[1,2]");
  assertEq(getPrefs(), DEF);
  localStorage.setItem(PREFS_KEY, JSON.stringify({ theme: "pink", randomGroupColor: "yes", autoConvert: true }));
  assertEq(getPrefs(), { theme: "dark", randomGroupColor: false, autoConvert: true });
  localStorage.setItem(PREFS_KEY, JSON.stringify({ theme: "light" }));
  assertEq(getPrefs(), { theme: "light", randomGroupColor: false, autoConvert: false });
  reset();
});

test("prefs: setPrefs пишет, рассылает и переживает чтение", () => {
  reset();
  const got = [];
  const off = onPrefs((p) => got.push(p));
  const r = setPrefs({ randomGroupColor: true });
  assertEq(r, { theme: "dark", randomGroupColor: true, autoConvert: false });
  assertEq(JSON.parse(localStorage.getItem(PREFS_KEY)), r);
  assertEq(getPrefs(), r);
  assertEq(got, [r]);
  off();
  setPrefs({ theme: "light" });
  assertEq(got.length, 1);
  reset();
});

test("prefs: migrateTheme берёт серверную тему только без записи", () => {
  reset();
  assertEq(migrateTheme("light"), true);
  assertEq(getPrefs().theme, "light");
  assertEq(migrateTheme("dark"), false); // запись уже есть
  assertEq(getPrefs().theme, "light");
  reset();
  assertEq(migrateTheme(undefined), false);
  assertEq(localStorage.getItem(PREFS_KEY), null);
  reset();
});

test("prefs: newGroupColor — null выключено, из палитры включено", () => {
  reset();
  assertEq(newGroupColor(), null);
  setPrefs({ randomGroupColor: true });
  for (let i = 0; i < 50; i++) assertEq(COLORS.includes(newGroupColor()), true);
  assertEq(newGroupColor(() => 0), COLORS[0]);
  assertEq(newGroupColor(() => 0.9999), COLORS[COLORS.length - 1]);
  reset();
});
