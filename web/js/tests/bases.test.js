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
  sec.el.querySelector(".bases-switch").click();
  await tick();
  assertEq(log[log.length - 1], ["bases.switch", { id: "b" }]);
  conn.send = () => Promise.reject(new Error("Занято"));
  sec.el.querySelector(".bases-switch").click();
  await tick();
  assertEq(toasts, ["Занято"]);
  sec.el.remove();
});
