// Модальные окна: confirm / prompt / выбор цвета. Рисуются в #overlay-root, фокус заперт внутри,
// Enter = OK, Esc = отмена. Анимация --t-med (при reduced-motion = 0).

export const COLORS = ["#e5534b", "#e08a2e", "#d4b13a", "#4caf6a", "#2fa9a0", "#4c8dff", "#8a63d2", "#d6639a"];

const rootEl = () => document.getElementById("overlay-root") || document.body;

function animMs() {
  const v = getComputedStyle(document.documentElement).getPropertyValue("--t-med").trim();
  const n = parseFloat(v);
  return Number.isFinite(n) ? n : 220;
}

const FOCUSABLE = 'button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])';
const stack = []; // открытые окна; клавиши обрабатывает верхнее

function onKey(e) {
  const top = stack[stack.length - 1];
  if (!top) return;
  if (e.key === "Escape") {
    e.preventDefault();
    e.stopPropagation();
    top.cancel();
  } else if (e.key === "Enter") {
    const t = e.target;
    // Enter на кнопке «Отмена» или на цвете — обычное нажатие кнопки
    if (t && t.tagName === "BUTTON" && t.closest(".modal") === top.dialog) {
      e.stopPropagation();
      return;
    }
    e.preventDefault();
    e.stopPropagation();
    top.ok();
  } else if (e.key === "Tab") {
    const items = [...top.dialog.querySelectorAll(FOCUSABLE)];
    if (!items.length) return;
    const first = items[0];
    const last = items[items.length - 1];
    const inside = top.dialog.contains(document.activeElement);
    if (e.shiftKey && (!inside || document.activeElement === first)) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && (!inside || document.activeElement === last)) {
      e.preventDefault();
      first.focus();
    }
  }
}

// build(dialog, finish) -> {ok, focus}: наполняет окно; ok() вызывается по Enter.
function openModal(build, cancelValue) {
  return new Promise((resolve) => {
    const prevFocus = document.activeElement;
    const backdrop = document.createElement("div");
    backdrop.className = "modal-backdrop";
    const dialog = document.createElement("div");
    dialog.className = "modal";
    dialog.setAttribute("role", "dialog");
    dialog.setAttribute("aria-modal", "true");
    backdrop.appendChild(dialog);
    let closed = false;
    const finish = (value) => {
      if (closed) return;
      closed = true;
      const i = stack.indexOf(entry);
      if (i >= 0) stack.splice(i, 1);
      if (!stack.length) document.removeEventListener("keydown", onKey, true);
      backdrop.classList.remove("open");
      setTimeout(() => backdrop.remove(), animMs());
      if (prevFocus && prevFocus.focus && document.contains(prevFocus)) prevFocus.focus();
      resolve(value);
    };
    const b = build(dialog, finish);
    const entry = { dialog, ok: b.ok, cancel: () => finish(cancelValue) };
    backdrop.addEventListener("pointerdown", (e) => {
      if (e.target === backdrop) entry.cancel(); // клик по затемнению = отмена
    });
    if (!stack.length) document.addEventListener("keydown", onKey, true);
    stack.push(entry);
    rootEl().appendChild(backdrop);
    requestAnimationFrame(() => backdrop.classList.add("open"));
    (b.focus || dialog.querySelector(FOCUSABLE) || dialog).focus();
  });
}

function textBlock(dialog, text) {
  const p = document.createElement("div");
  p.className = "modal-text";
  // "\n" -> переносы строк (textContent + pre-line в CSS), без HTML-вставки
  p.textContent = String(text);
  dialog.appendChild(p);
  return p;
}

function buttons(dialog, finish, { okLabel, cancelLabel = "Отмена", danger = false, cancelValue }) {
  const row = document.createElement("div");
  row.className = "modal-buttons";
  const cancel = document.createElement("button");
  cancel.type = "button";
  cancel.className = "modal-cancel";
  cancel.textContent = cancelLabel;
  cancel.addEventListener("click", () => finish(cancelValue));
  const ok = document.createElement("button");
  ok.type = "button";
  ok.className = "modal-ok" + (danger ? " danger" : "");
  ok.textContent = okLabel;
  row.append(cancel, ok);
  dialog.appendChild(row);
  return { ok, cancel };
}

// -> Promise<boolean>
export function confirm(text, { danger = false, okLabel = danger ? "Подтвердить" : "OK", cancelLabel = "Отмена" } = {}) {
  return openModal((dialog, finish) => {
    if (danger) dialog.classList.add("danger");
    textBlock(dialog, text);
    const { ok } = buttons(dialog, finish, { okLabel, cancelLabel, danger, cancelValue: false });
    ok.addEventListener("click", () => finish(true));
    return { ok: () => finish(true), focus: ok };
  }, false);
}

// -> Promise<string|null> (null — отмена)
export function prompt(text, value = "") {
  return openModal((dialog, finish) => {
    textBlock(dialog, text);
    const input = document.createElement("input");
    input.type = "text";
    input.className = "modal-input";
    input.value = value ?? "";
    input.setAttribute("aria-label", String(text));
    dialog.appendChild(input);
    const { ok } = buttons(dialog, finish, { okLabel: "OK", cancelValue: null });
    ok.addEventListener("click", () => finish(input.value));
    setTimeout(() => input.select && input.select(), 0);
    return { ok: () => finish(input.value), focus: input };
  }, null);
}

// -> Promise<string|null|undefined>: цвет, null — «без цвета», undefined — отмена
export function pickColor(current = null) {
  return openModal((dialog, finish) => {
    textBlock(dialog, "Цвет группы");
    const grid = document.createElement("div");
    grid.className = "color-grid";
    let firstSel = null;
    for (const c of COLORS) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "swatch" + (c === current ? " current" : "");
      b.style.background = c;
      b.dataset.color = c;
      b.title = c;
      b.setAttribute("aria-label", "Цвет " + c);
      b.addEventListener("click", () => finish(c));
      grid.appendChild(b);
      if (c === current) firstSel = b;
    }
    dialog.appendChild(grid);
    const none = document.createElement("button");
    none.type = "button";
    none.className = "swatch-none" + (current == null ? " current" : "");
    none.textContent = "Без цвета";
    none.addEventListener("click", () => finish(null));
    dialog.appendChild(none);
    const row = document.createElement("div");
    row.className = "modal-buttons";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "modal-cancel";
    cancel.textContent = "Отмена";
    cancel.addEventListener("click", () => finish(undefined));
    row.appendChild(cancel);
    dialog.appendChild(row);
    return { ok: () => finish(current ?? null), focus: firstSel || (current == null ? none : grid.firstChild) };
  }, undefined);
}
