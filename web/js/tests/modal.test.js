import { test, assertEq } from "./harness.js";
import { confirm, prompt } from "../modal.js";

const tick = (ms = 20) => new Promise((r) => setTimeout(r, ms));
const enterOnBody = () => {
  if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
  document.body.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
};

test("modal: Enter вне кнопок не подтверждает опасное действие", async () => {
  let result = null;
  confirm("Точно?", { danger: true }).then((v) => (result = v));
  await tick();
  enterOnBody();
  await tick();
  assertEq(result, null);
  assertEq(!!document.querySelector(".modal-backdrop.open"), true);
  document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
  await tick();
  assertEq(result, false);
});

test("modal: Enter на кнопке OK опасного окна не подтверждает сам, подтверждает нажатие кнопки", async () => {
  let result = null;
  confirm("Точно?", { danger: true }).then((v) => (result = v));
  await tick();
  const ok = [...document.querySelectorAll(".modal-backdrop.open")].pop().querySelector(".modal-ok");
  ok.focus();
  ok.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
  assertEq(result, null);
  ok.click();
  await tick();
  assertEq(result, true);
});

test("modal: Enter в обычном окне по-прежнему подтверждает", async () => {
  let result = null;
  confirm("Продолжить?").then((v) => (result = v));
  await tick();
  enterOnBody();
  await tick();
  assertEq(result, true);
});

test("modal: prompt с validate — ошибка под полем, окно остаётся, потом закрывается", async () => {
  let result = "none";
  const calls = [];
  prompt("Имя:", "bad", { validate: async (v) => { calls.push(v); return v === "good" ? null : "Плохое имя"; } })
    .then((v) => (result = v));
  await tick();
  const dlg = () => [...document.querySelectorAll(".modal-backdrop.open")].pop();
  dlg().querySelector(".modal-ok").click();
  await tick();
  assertEq(result, "none");
  assertEq(dlg().querySelector(".modal-error").textContent, "Плохое имя");
  assertEq(dlg().querySelector(".modal-error").hidden, false);
  assertEq(dlg().querySelector(".modal-input").value, "bad");
  const input = dlg().querySelector(".modal-input");
  input.value = "good";
  input.dispatchEvent(new Event("input", { bubbles: true }));
  assertEq(dlg().querySelector(".modal-error").hidden, true);
  dlg().querySelector(".modal-ok").click();
  await tick();
  assertEq(result, "good");
  assertEq(calls, ["bad", "good"]);
});
