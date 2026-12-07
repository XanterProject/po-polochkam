// Источники, назначение, «Применить» (предпросмотр → подтверждение → запуск → отчёт),
// возобновление после сбоя, индикатор сканирования.
import { confirm, openCustom } from "./modal.js";
import { showToast } from "./toast.js";

const nf = new Intl.NumberFormat("ru-RU");

// ---------- чистые функции ----------

export const formatCount = (n) => nf.format(Number(n) || 0);

// Русские формы числа: 1 файл, 2 файла, 5 файлов, 11 файлов, 21 файл.
export function plural(n, one, few, many) {
  const a = Math.abs(Math.trunc(Number(n) || 0));
  const m10 = a % 10;
  const m100 = a % 100;
  if (m10 === 1 && m100 !== 11) return one;
  if (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14)) return few;
  return many;
}

export function summaryText(s) {
  const n = s.moves | 0;
  const k = s.dirs | 0;
  const skipped = s.skipped_dirs | 0;
  const renames = s.renames | 0; // отдельные переименования + переносы под новым именем
  const renamesSkipped = s.renames_skipped | 0;
  return (
    `Будет перемещено ${formatCount(n)} ${plural(n, "файл", "файла", "файлов")} ` +
    `и ${formatCount(k)} ${plural(k, "папка", "папки", "папок")}, ` +
    `из них ${formatCount(s.to_trash)} в !УДАЛЕНИЕ!, ${formatCount(s.to_unsorted)} в „Не распределённое“; ` +
    `ярлыков ${formatCount(s.links)}; будет удалено пустых папок ${formatCount(s.rmdirs)}.\n` +
    (renames ? `Переименовать: ${formatCount(renames)}\n` : "") +
    (renamesSkipped ? `Не будет переименовано: ${formatCount(renamesSkipped)}\n` : "") +
    (skipped
      ? `Папок не будет перенесено: ${formatCount(skipped)} — внутри них лежит папка назначения.\n`
      : "") +
    "УВЕРЕНЫ? Данное действие не обратимо."
  );
}

export function resumeText(remaining) {
  const n = remaining | 0;
  const left = plural(n, "осталась", "осталось", "осталось");
  return `Предыдущее применение прервано, ${left} ${formatCount(n)} ${plural(n, "операция", "операции", "операций")}. Продолжить?`;
}

// Интервал скана: целое 1..120; не число -> null.
export function clampInterval(v) {
  const s = String(v).trim().replace(",", ".");
  const n = Math.round(Number(s));
  if (s === "" || !Number.isFinite(n)) return null;
  return Math.min(120, Math.max(1, n));
}

export const RESET_TEXT = "Сбросить разметку (базу)? Копия будет сохранена.";
export const UNAVAILABLE = "Недоступно"; // сервер без баз
const RESET_DONE_TEXT = "Готово. " + RESET_TEXT;
export const PLAN_CHANGED = "План изменился — проверьте ещё раз";
export const PENDING_HINT = "Сначала продолжите или отмените прерванное применение";
export const ABANDON_TEXT = "Прерванное применение будет отменено. Уже перенесённые файлы останутся на новых местах.";
export const CONN_LOST_APPLY = "Соединение потеряно во время применения — состояние будет показано после переподключения";

export function reportText(r) {
  return `Перемещено файлов: ${formatCount(r.moved)}, папок: ${formatCount(r.moved_dirs)}, ярлыков: ${formatCount(r.links)}, ` +
    `удалено папок: ${formatCount((r.removed_dirs || []).length)}` +
    (r.renamed ? `, переименовано: ${formatCount(r.renamed)}` : "");
}

export function nothingToApply(s) {
  return !(s.moves || s.dirs || s.links || s.rmdirs || s.renames);
}

export const progressText = (done, total) => `Применение… ${formatCount(done)} из ${formatCount(total)}`;

const pathKey = (p) => String(p || "").replace(/\//g, "\\").replace(/\\+$/, "").toLowerCase();

// Сколько файлов, ещё лежащих в источнике, разложено по группам или помечено тегами:
// их раскладка пропадёт, если источник убрать.
export function sourceWorkCount(files, src) {
  const root = pathKey(src) + "\\";
  let n = 0;
  for (const f of files || []) {
    if (!pathKey(f.path).startsWith(root)) continue;
    if (f.group_id !== null && f.group_id !== undefined) n++;
    else if (f.tags && f.tags.length) n++;
  }
  return n;
}

export function removeSourceText(path, n) {
  const q = `Убрать источник „${path}“?`;
  if (!n) return q;
  return (
    `${q} ${formatCount(n)} ${plural(n, "файл", "файла", "файлов")} из него ` +
    `${plural(n, "разложен", "разложены", "разложены")} по группам — ` +
    `${plural(n, "его", "их", "их")} раскладка будет потеряна.`
  );
}

// ---------- DOM ----------

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function button(cls, text) {
  const b = el("button", cls, text);
  b.type = "button";
  return b;
}

function reportDialog(result) {
  const failed = result.failed || [];
  return openCustom((dialog, finish) => {
    dialog.classList.add("wide", "apply-report");
    dialog.appendChild(el("div", "modal-text report-done", reportText(result)));
    if (result.error) dialog.appendChild(el("div", "modal-text report-error", result.error));
    if (failed.length) {
      dialog.appendChild(el("div", "modal-text report-failed", `Не выполнено: ${formatCount(failed.length)}`));
      const wrap = el("div", "report-table");
      const table = el("table");
      const head = el("tr");
      for (const h of ["Откуда", "Куда", "Причина"]) head.appendChild(el("th", "", h));
      table.appendChild(el("thead")).appendChild(head);
      const body = el("tbody");
      for (const f of failed) {
        const tr = el("tr");
        for (const v of [f.src, f.dst, f.error]) {
          const td = el("td", "", v == null || v === "" ? "—" : String(v));
          td.title = td.textContent;
          tr.appendChild(td);
        }
        body.appendChild(tr);
      }
      table.appendChild(body);
      wrap.appendChild(table);
      dialog.appendChild(wrap);
    }
    const row = el("div", "modal-buttons");
    const close = button("modal-ok", "Закрыть");
    close.addEventListener("click", () => finish(true));
    row.appendChild(close);
    dialog.appendChild(row);
    return { ok: () => finish(true), focus: close };
  }, true);
}

export function createApply({ store, conn, toolbarEl, scanEl, overlayRoot = document.getElementById("overlay-root") }) {
  const toast = (m, info = false) => showToast(m, overlayRoot, 6000, info ? "info" : "error");
  const fail = (e) => toast(e && e.message ? e.message : String(e));

  let applying = false; // идёт предпросмотр/применение (блокирует кнопку)
  let picking = false;
  let overlay = null;
  let previewWaiter = null; // {resolve, reject}
  let resumeAsked = false;
  let pendingRun = null; // прерванное применение, которое ещё не продолжено и не отменено
  let mine = false; // применение запущено из этой вкладки: только она показывает отчёт

  // ----- панель -----
  toolbarEl.textContent = "";
  const srcBox = el("div", "tb-sources");
  srcBox.appendChild(el("span", "tb-label", "Источники:"));
  const chips = el("div", "tb-chips");
  srcBox.appendChild(chips);
  const addBtn = button("tb-add-source", "+ Источник");
  srcBox.appendChild(addBtn);
  const destBox = el("div", "tb-dest");
  destBox.appendChild(el("span", "tb-label", "Назначение:"));
  const destPath = el("span", "tb-dest-path");
  destBox.appendChild(destPath);
  const destBtn = button("tb-pick-dest", "Выбрать…");
  destBox.appendChild(destBtn);
  const applyBtn = button("tb-apply", "Применить");
  destBox.appendChild(applyBtn);
  toolbarEl.append(srcBox, destBox);

  // ----- индикатор скана -----
  scanEl.textContent = "";
  scanEl.removeAttribute("aria-live");
  const status = el("span", "scan-status");
  status.setAttribute("aria-live", "polite");
  const nowBtn = button("scan-now", "Обновить сейчас");
  const label = el("label", "scan-interval");
  label.append("Обновлять каждые ");
  const input = el("input", "scan-interval-input");
  input.type = "number";
  input.min = "1";
  input.max = "120";
  input.step = "1";
  label.append(input, " мин");
  scanEl.append(status, nowBtn, label);

  let lastScanAt = null;
  let wasRunning = !!store.scan().running;
  let srcKey = null;

  const scanning = () => !!store.scan().running;
  const blocked = () => applying || scanning();

  function render() {
    const st = store.settings();
    const sources = st.sources || [];
    const key = JSON.stringify(sources);
    if (key !== srcKey) {
      srcKey = key;
      chips.textContent = "";
      sources.forEach((path) => {
        const chip = el("span", "chip src-chip");
        chip.title = path;
        chip.appendChild(el("span", "chip-path", path));
        const x = button("chip-x", "×");
        x.title = "Убрать источник";
        x.setAttribute("aria-label", "Убрать источник " + path);
        x.addEventListener("click", () => removeSource(path));
        chip.appendChild(x);
        chips.appendChild(chip);
      });
    }
    const dest = st.destination || "";
    destPath.textContent = dest || "не выбрано";
    destPath.title = dest;
    destPath.classList.toggle("empty", !dest);
    applyBtn.disabled = !dest || blocked() || !!pendingRun;
    applyBtn.title = pendingRun ? PENDING_HINT : "";
    addBtn.disabled = picking;
    destBtn.disabled = picking;

    const sc = store.scan();
    if (wasRunning && !sc.running) lastScanAt = new Date();
    wasRunning = !!sc.running;
    status.classList.toggle("active", !!sc.running);
    scanEl.classList.toggle("active", !!sc.running);
    status.textContent = sc.running
      ? `Сканирование… ${formatCount(sc.scanned)}`
      : lastScanAt
        ? "Обновлено в " + lastScanAt.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })
        : "";
    nowBtn.disabled = blocked();
    if (document.activeElement !== input && st.scan_interval_min !== undefined) {
      input.value = String(st.scan_interval_min);
    }
  }

  // ----- источники / назначение -----
  async function pick() {
    if (picking) return null;
    picking = true;
    render();
    try {
      const r = await conn.send("shell.pick_folder", { initial: store.settings().destination || undefined });
      return r && r.path ? r.path : null;
    } catch (e) {
      fail(e);
      return null;
    } finally {
      picking = false;
      render();
    }
  }

  const samePath = (a, b) => a.replace(/[\\/]+$/, "").toLowerCase() === b.replace(/[\\/]+$/, "").toLowerCase();

  async function addSource() {
    const path = await pick();
    if (!path) return;
    const cur = store.settings().sources || [];
    if (cur.some((s) => samePath(s, path))) return toast("Эта папка уже добавлена в источники");
    conn.send("settings.set", { sources: [...cur, path] }).catch(fail);
  }

  async function removeSource(path) {
    const n = sourceWorkCount(store.files ? store.files() : [], path);
    if (!(await confirm(removeSourceText(path, n), { danger: true, okLabel: "Убрать" }))) return;
    const cur = store.settings().sources || [];
    conn.send("settings.set", { sources: cur.filter((s) => s !== path) }).catch(fail);
  }

  async function pickDest() {
    const path = await pick();
    if (!path) return;
    conn.send("settings.set", { destination: path }).catch(fail);
  }

  // ----- применение -----
  function swallowKeys(e) {
    e.preventDefault();
    e.stopPropagation();
  }
  function showOverlay() {
    if (overlay) return;
    overlay = el("div", "apply-overlay");
    overlay.setAttribute("role", "alertdialog");
    overlay.setAttribute("aria-busy", "true");
    overlay.setAttribute("aria-label", "Применение");
    overlay.tabIndex = -1;
    overlay.appendChild(el("div", "apply-spinner"));
    overlay.appendChild(el("div", "apply-overlay-text", "Применение…"));
    overlayRoot.appendChild(overlay);
    document.addEventListener("keydown", swallowKeys, true);
    overlay.focus();
  }
  function hideOverlay() {
    if (!overlay) return;
    overlay.remove();
    overlay = null;
    document.removeEventListener("keydown", swallowKeys, true);
  }

  function end() {
    applying = false;
    hideOverlay();
    render();
  }

  async function run(send) {
    applying = true;
    mine = true;
    showOverlay();
    render();
    try {
      await send(); // ack; результат придёт сообщением apply_result
    } catch (e) {
      mine = false;
      end();
      if (e && e.message === PLAN_CHANGED) {
        toast(PLAN_CHANGED);
        return startApply(); // заново: новый предпросмотр и новое подтверждение
      }
      fail(e);
    }
  }

  async function startApply() {
    if (blocked() || pendingRun) return;
    applying = true; // на время предпросмотра и вопроса
    render();
    let preview = null;
    try {
      const waiting = new Promise((resolve, reject) => (previewWaiter = { resolve, reject }));
      try {
        await conn.send("apply.preview");
      } catch (e) {
        previewWaiter = null;
        throw e;
      }
      preview = await waiting;
    } catch (e) {
      applying = false;
      render();
      return fail(e);
    }
    const summary = preview.summary || {};
    if (nothingToApply(summary)) {
      applying = false;
      render();
      return toast("Применять нечего: все файлы уже на своих местах");
    }
    const ok = await confirm(summaryText(summary), { danger: true, okLabel: "Применить" });
    if (!ok) {
      applying = false;
      render();
      return;
    }
    await run(() => conn.send("apply.run", { token: preview.token }));
  }

  async function offerResume(m) {
    pendingRun = { run_id: m.run_id, remaining: m.remaining };
    render();
    if (resumeAsked || applying) return;
    resumeAsked = true;
    try {
      if (await confirm(resumeText(m.remaining), { okLabel: "Продолжить" })) {
        pendingRun = null;
        await run(() => conn.send("apply.resume", { run_id: m.run_id }));
        return;
      }
      // отказ от продолжения: прерванный запуск нельзя оставлять висеть рядом с новым
      if (await confirm(ABANDON_TEXT, { danger: true, okLabel: "Отменить применение", cancelLabel: "Назад" })) {
        try {
          await conn.send("apply.abandon", { run_id: m.run_id });
          pendingRun = null;
        } catch (e) {
          fail(e);
        }
      }
    } finally {
      resumeAsked = false;
      render();
    }
  }

  conn.on("apply_preview", (m) => {
    if (previewWaiter) {
      const w = previewWaiter;
      previewWaiter = null;
      w.resolve(m);
    }
  });
  // После успешного «Применить»: предложить начать с чистой разметки. Сервер без баз — тихо ничего.
  let resetting = false;
  async function offerReset() {
    if (resetting) return;
    resetting = true;
    try {
      await conn.send("bases.list"); // сервер без баз («Недоступно») — вопроса нет
      if (!(await confirm(RESET_DONE_TEXT, { okLabel: "Сбросить", cancelLabel: "Остаться" }))) {
        resetting = false;
        return;
      }
      await conn.send("bases.reset"); // дальше придёт reload
    } catch (e) {
      resetting = false;
      if (e && e.message !== UNAVAILABLE) toast(e.message || String(e));
      return;
    }
    resetting = false;
  }
  conn.on("apply_result", (m) => {
    const wasMine = mine;
    mine = false;
    pendingRun = null;
    end();
    if (wasMine) {
      const clean = !m.error && !(m.failed || []).length;
      reportDialog(m).then(() => (clean ? offerReset() : null));
    }
    else toast(m.error ? m.error : "Применение выполнено в другой вкладке", true);
  });
  conn.on("apply_progress", (m) => {
    const t = overlay && overlay.querySelector(".apply-overlay-text");
    if (t) t.textContent = progressText(m.done, m.total);
  });
  conn.on("apply_abandoned", () => {
    pendingRun = null;
    render();
  });
  conn.on("resume_available", offerResume);
  conn.on("close", () => {
    if (previewWaiter) {
      const w = previewWaiter;
      previewWaiter = null;
      w.reject(new Error("Соединение потеряно"));
    }
    if (overlay && mine) {
      mine = false;
      toast(CONN_LOST_APPLY);
    }
    if (applying) end();
  });
  conn.on("error", (m) => {
    // ошибка без запроса (например, сбой фонового скана)
    if (m.req === undefined || m.req === null) toast(m.message);
  });

  // ----- события -----
  addBtn.addEventListener("click", addSource);
  destBtn.addEventListener("click", pickDest);
  applyBtn.addEventListener("click", startApply);
  nowBtn.addEventListener("click", () => conn.send("scan.now").catch(fail));
  input.addEventListener("change", () => {
    const cur = store.settings().scan_interval_min;
    const v = clampInterval(input.value);
    if (v === null) {
      input.value = String(cur ?? "");
      return;
    }
    input.value = String(v);
    if (v !== cur) {
      conn.send("settings.set", { scan_interval_min: v }).catch((e) => {
        input.value = String(store.settings().scan_interval_min ?? "");
        fail(e);
      });
    }
  });

  store.subscribe(render);
  render();
  return { render, startApply, addSource, pickDest };
}
