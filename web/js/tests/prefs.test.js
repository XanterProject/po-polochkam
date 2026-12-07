import { test, assertEq } from "./harness.js";
import { getPrefs, setPrefs, onPrefs, migrateTheme, newGroupColor, PREFS_KEY } from "../prefs.js";
import { COLORS } from "../modal.js";

const DEF = { theme: "dark", randomGroupColor: false, autoConvert: false, fontScale: 100 };
const reset = () => localStorage.removeItem(PREFS_KEY);

test("prefs: пусто, битый, чужой и частичный JSON -> значения по умолчанию по полям", () => {
  reset();
  assertEq(getPrefs(), DEF);
  localStorage.setItem(PREFS_KEY, "{oops");
  assertEq(getPrefs(), DEF);
  localStorage.setItem(PREFS_KEY, "[1,2]");
  assertEq(getPrefs(), DEF);
  localStorage.setItem(PREFS_KEY, JSON.stringify({ theme: "pink", randomGroupColor: "yes", autoConvert: true }));
  assertEq(getPrefs(), { theme: "dark", randomGroupColor: false, autoConvert: true, fontScale: 100 });
  localStorage.setItem(PREFS_KEY, JSON.stringify({ theme: "light" }));
  assertEq(getPrefs(), { theme: "light", randomGroupColor: false, autoConvert: false, fontScale: 100 });
  reset();
});

test("prefs: setPrefs пишет, рассылает и переживает чтение", () => {
  reset();
  const got = [];
  const off = onPrefs((p) => got.push(p));
  const r = setPrefs({ randomGroupColor: true });
  assertEq(r, { theme: "dark", randomGroupColor: true, autoConvert: false, fontScale: 100 });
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

test("prefs: fontScale — только 90/100/115/130, иначе 100", () => {
  reset();
  assertEq(getPrefs().fontScale, 100);
  for (const v of [90, 100, 115, 130]) assertEq(setPrefs({ fontScale: v }).fontScale, v);
  for (const v of [80, "130", null, 1000, NaN]) {
    localStorage.setItem(PREFS_KEY, JSON.stringify({ fontScale: v }));
    assertEq(getPrefs().fontScale, 100);
  }
  assertEq(setPrefs({ fontScale: 77 }).fontScale, 100);
  reset();
});
