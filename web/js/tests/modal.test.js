import { test, assertEq } from "./harness.js";
import { confirm } from "../modal.js";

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
