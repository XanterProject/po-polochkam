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
  return (
    `Будет перемещено ${formatCount(n)} ${plural(n, "файл", "файла", "файлов")}, ` +
    `из них ${formatCount(s.to_trash)} в !УДАЛЕНИЕ!, ${formatCount(s.to_unsorted)} в „Не распределённое“; ` +
    `ярлыков ${formatCount(s.links)}; будет удалено пустых папок ${formatCount(s.rmdirs)}.\n` +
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

export function nothingToApply(s) {
  return !(s.moves || s.links || s.rmdirs);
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
    dialog.appendChild(el("div", "modal-text report-done", `Выполнено: ${formatCount(result.done)}`));
    const dirs = (result.removed_dirs || []).length;
    if (dirs) dialog.appendChild(el("div", "modal-text report-dirs", `Удалено пустых папок: ${formatCount(dirs)}`));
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
  const toast = (m) => showToast(m, overlayRoot);
  const fail = (e) => toast(e && e.message ? e.message : String(e));

  let applying = false; // идёт предпросмотр/применение (блокирует кнопку)
  let picking = false;
  let overlay = null;
  let previewWaiter = null;
  let resumeAsked = false;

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
    applyBtn.disabled = !dest || blocked();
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

  function removeSource(path) {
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
    showOverlay();
    render();
    try {
      await send(); // ack; результат придёт сообщением apply_result
    } catch (e) {
      end();
      fail(e);
    }
  }

  async function startApply() {
    if (blocked()) return;
    applying = true; // на время предпросмотра и вопроса
    render();
    let summary = null;
    try {
      const waiting = new Promise((resolve) => (previewWaiter = resolve));
      try {
        await conn.send("apply.preview");
      } catch (e) {
        previewWaiter = null;
        throw e;
      }
      summary = await waiting;
    } catch (e) {
      applying = false;
      render();
      return fail(e);
    }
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
    await run(() => conn.send("apply.run"));
  }

  conn.on("apply_preview", (m) => {
    if (previewWaiter) {
      const w = previewWaiter;
      previewWaiter = null;
      w(m.summary || {});
    }
  });
  conn.on("apply_result", (m) => {
    end();
    reportDialog(m);
  });
  conn.on("resume_available", async (m) => {
    if (resumeAsked || applying) return;
    resumeAsked = true;
    const ok = await confirm(resumeText(m.remaining));
    resumeAsked = false;
    if (ok) await run(() => conn.send("apply.resume", { run_id: m.run_id }));
  });
  conn.on("close", () => {
    previewWaiter = null;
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
