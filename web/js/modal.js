// Модальные окна: confirm / prompt / выбор цвета. Рисуются в #overlay-root, фокус заперт внутри,
// Enter = OK, Esc = отмена. Анимация --t-med (при reduced-motion = 0).

export const COLORS = ["#e5534b", "#e08a2e", "#d4b13a", "#4caf6a", "#2fa9a0", "#4c8dff", "#8a63d2", "#d6639a"];

const rootEl = () => document.getElementById("overlay-root") || document.body;

function animMs() {
  const v = getComputedStyle(document.documentElement).getPropertyValue("--t-med").trim();
  const n = parseFloat(v);
  if (!Number.isFinite(n)) return 220;
  return /\ds$/.test(v) && !/ms$/.test(v) ? n * 1000 : n; // "0.22s" или "220ms"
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
    // опасное действие Enter не подтверждает: только нажатие самой кнопки OK
    if (top.dialog.classList.contains("danger")) return;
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

// Для окон с произвольным содержимым (отчёт о применении).
export function openCustom(build, cancelValue) {
  return openModal(build, cancelValue);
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
    return { ok: () => finish(true), focus: danger ? dialog.querySelector(".modal-cancel") : ok };
  }, false);
}

// -> Promise<string|null> (null — отмена). select: [start, end] — что выделить в поле (по умолчанию всё).
// validate(value) -> Promise<string|null>: строка — ошибка под полем (окно остаётся), null — закрыть с результатом.
export function prompt(text, value = "", { select = null, validate = null } = {}) {
  return openModal((dialog, finish) => {
    textBlock(dialog, text);
    const input = document.createElement("input");
    input.type = "text";
    input.className = "modal-input";
    input.value = value ?? "";
    input.setAttribute("aria-label", String(text));
    dialog.appendChild(input);
    const err = document.createElement("div");
    err.className = "modal-error";
    err.setAttribute("role", "alert");
    err.hidden = true;
    dialog.appendChild(err);
    const { ok } = buttons(dialog, finish, { okLabel: "OK", cancelValue: null });
    let busy = false;
    const submit = async () => {
      if (!validate) return finish(input.value);
      if (busy) return;
      busy = true;
      ok.disabled = true;
      let msg = null;
      try {
        msg = await validate(input.value);
      } catch (e) {
        msg = e && e.message ? e.message : String(e);
      }
      busy = false;
      ok.disabled = false;
      if (msg) {
        err.textContent = msg;
        err.hidden = false;
        input.focus();
      } else {
        finish(input.value);
      }
    };
    input.addEventListener("input", () => { err.hidden = true; });
    ok.addEventListener("click", submit);
    const pick = () => {
      if (select) input.setSelectionRange(select[0], select[1]);
      else if (input.select) input.select();
    };
    // выделение — сразу при фокусе (окно ставит его синхронно) и ещё раз после кадра на случай,
    // если браузер переставит курсор в конец
    input.addEventListener("focus", pick, { once: true });
    setTimeout(pick, 0);
    return { ok: submit, focus: input };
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

// ---------- выбор группы ----------
const collator = new Intl.Collator("ru", { numeric: true, sensitivity: "base" });

// Чистая: [{id, path:"Родитель / Дочерняя"}] по ru-коллатору; без excludeId и без trash-группы.
export function buildGroupPaths(groups, excludeId = null) {
  const byId = new Map(groups.map((g) => [g.id, g]));
  const pathOf = (g) => {
    const parts = [];
    const seen = new Set();
    for (let c = g; c && !seen.has(c.id); c = byId.get(c.parent_id)) {
      seen.add(c.id);
      parts.unshift(c.name);
    }
    return parts.join(" / ");
  };
  return groups
    .filter((g) => g.kind !== "trash" && g.id !== excludeId)
    .map((g) => ({ id: g.id, path: pathOf(g) }))
    .sort((a, b) => collator.compare(a.path, b.path));
}

export function filterGroupPaths(items, query) {
  const q = (query || "").trim().toLowerCase();
  return q ? items.filter((it) => it.path.toLowerCase().includes(q)) : items;
}

// items = buildGroupPaths(...) -> Promise<id|undefined> (undefined — отмена)
export function pickGroup(title, items) {
  return openModal((dialog, finish) => {
    textBlock(dialog, title);
    const input = document.createElement("input");
    input.type = "text";
    input.className = "modal-input";
    input.placeholder = "Фильтр";
    input.setAttribute("aria-label", "Фильтр групп");
    dialog.appendChild(input);
    const list = document.createElement("div");
    list.className = "group-list";
    list.setAttribute("role", "listbox");
    dialog.appendChild(list);
    let shown = [];
    let cur = 0;
    const mark = () => {
      [...list.children].forEach((n, i) => n.classList.toggle("focus", i === cur));
      const n = list.children[cur];
      if (n && n.scrollIntoView) n.scrollIntoView({ block: "nearest" });
    };
    const render = () => {
      shown = filterGroupPaths(items, input.value);
      cur = 0;
      list.textContent = "";
      for (const it of shown) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "group-item";
        b.setAttribute("role", "option");
        b.dataset.id = it.id;
        b.textContent = it.path;
        b.addEventListener("click", () => finish(it.id));
        list.appendChild(b);
      }
      if (!shown.length) {
        const e = document.createElement("div");
        e.className = "group-empty";
        e.textContent = "Нет подходящих групп";
        list.appendChild(e);
      }
      mark();
    };
    input.addEventListener("input", render);
    input.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
      e.preventDefault();
      if (shown.length) cur = (cur + (e.key === "ArrowDown" ? 1 : -1) + shown.length) % shown.length;
      mark();
    });
    render();
    const row = document.createElement("div");
    row.className = "modal-buttons";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "modal-cancel";
    cancel.textContent = "Отмена";
    cancel.addEventListener("click", () => finish(undefined));
    row.appendChild(cancel);
    dialog.appendChild(row);
    return { ok: () => shown.length && finish(shown[cur].id), focus: input };
  }, undefined);
}
