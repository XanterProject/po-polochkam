import { test, assertEq } from "./harness.js";
import { formatBaseLine, formatStamp, buildBasesSection, resetBase, RESET_TEXT } from "../bases.js";

const tick = (ms = 10) => new Promise((r) => setTimeout(r, ms));
const nb = (s) => s.replace(/\s/g, " ");

test("formatBaseLine: date, groups, placed", () => {
  assertEq(nb(formatBaseLine({ created: "2026-12-07T09:14:00", groups: 27, placed: 131 })), "создана 07.12, 27 групп, 131 разложено");
  assertEq(nb(formatBaseLine({ created: "2026-12-03T10:00:00", groups: 1, placed: 1 })), "создана 03.12, 1 группа, 1 разложено");
  assertEq(nb(formatBaseLine({ created: null, groups: null, placed: null })), "создана —, — групп, — разложено");
});

test("formatStamp", () => {
  assertEq(formatStamp("2026-12-07T09:14:05"), "07.12 09:14");
  assertEq(formatStamp(null), "—");
});

test("resetBase asks first and sends bases.reset", async () => {
  const log = [];
  const conn = { send: (t) => { log.push(t); return Promise.resolve({}); } };
  let asked = "";
  assertEq(await resetBase({ conn, confirm: (t) => { asked = t; return Promise.resolve(false); } }), false);
  assertEq(log, []);
  assertEq(asked, RESET_TEXT);
  assertEq(await resetBase({ conn, confirm: () => Promise.resolve(true) }), true);
  assertEq(log, ["bases.reset"]);
});

test("section lists current, backups and versions; actions send requests", async () => {
  const log = [];
  const info = {
    current: { id: "a", created: "2026-12-07T09:14:00", groups: 2, placed: 3, items: 5, backups: [{ file: "f1.db", at: "2026-12-07T09:14:00" }] },
    versions: [{ id: "b", created: "2026-12-03T10:00:00", groups: null, placed: null, items: null }],
  };
  const conn = { send: (t, p) => { log.push([t, p]); return Promise.resolve(t === "bases.list" ? { type: "bases", ...info } : { type: "ack" }); } };
  const toasts = [];
  const asked = [];
  const sec = buildBasesSection({ conn, confirm: (t) => { asked.push(t); return Promise.resolve(true); }, toast: (m) => toasts.push(m) });
  document.body.appendChild(sec.el);
  await sec.refresh();
  assertEq(sec.el.querySelectorAll(".bases-restore").length, 1);
  sec.el.querySelector(".bases-restore").click();
  await tick();
  assertEq(nb(asked[0]), "Откатить текущую базу на копию от 07.12 09:14? Текущее состояние сохранится копией.");
  assertEq(log[log.length - 1], ["bases.restore", { file: "f1.db" }]);
  sec.el.remove();
  // после отправленной смены раздел заблокирован (дальше reload); новый раздел — отдельная проверка
  const sec2 = buildBasesSection({ conn, confirm: () => Promise.resolve(true), toast: (m) => toasts.push(m) });
  document.body.appendChild(sec2.el);
  await sec2.refresh();
  sec2.el.querySelector(".bases-switch").click();
  await tick();
  assertEq(log[log.length - 1], ["bases.switch", { id: "b" }]);
  sec2.el.remove();
  const sec3 = buildBasesSection({ conn: { send: (t) => (t === "bases.list" ? Promise.resolve({ type: "bases", ...info }) : Promise.reject(new Error("Занято"))) }, confirm: () => Promise.resolve(true), toast: (m) => toasts.push(m) });
  document.body.appendChild(sec3.el);
  await sec3.refresh();
  sec3.el.querySelector(".bases-switch").click();
  await tick();
  assertEq(toasts, ["Занято"]);
  assertEq(sec3.el.querySelector(".bases-switch").disabled, false); // отказ сервера — кнопки снова доступны
  sec3.el.remove();
});

test("section: двойной щелчок «Переключиться» шлёт один запрос, кнопки заблокированы", async () => {
  const log = [];
  const info = { current: { id: "a", created: null, groups: 0, placed: 0, backups: [] }, versions: [{ id: "b", created: null, groups: 1, placed: 1 }] };
  const conn = { send: (t, p) => { log.push(t); return t === "bases.list" ? Promise.resolve({ type: "bases", ...info }) : new Promise(() => {}); } };
  const sec = buildBasesSection({ conn, confirm: () => Promise.resolve(true), toast: () => {} });
  document.body.appendChild(sec.el);
  await sec.refresh();
  const b = sec.el.querySelector(".bases-switch");
  b.click();
  b.click();
  await tick();
  assertEq(log.filter((t) => t === "bases.switch").length, 1);
  assertEq([...sec.el.querySelectorAll("button")].every((x) => x.disabled), true);
  sec.el.remove();
});
