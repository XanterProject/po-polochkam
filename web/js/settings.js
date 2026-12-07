// Окно настроек (кнопка «Настройки»): оформление, поведение, сервис; внизу — копирайт и версия.
import { openCustom, confirm } from "./modal.js";
import { getPrefs, setPrefs, FONT_SCALES } from "./prefs.js";
import { clampInterval } from "./apply.js";
import { buildDebugPanel, createShutdown } from "./help.js";
import { buildBasesSection } from "./bases.js";
import { showToast } from "./toast.js";

export const AUTHOR = "XanterProject";

export function copyrightLine(version) {
  return `© 2026 ${AUTHOR} · MIT · версия ${version || "—"}`;
}

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function checkbox(cls, label, checked, onChange) {
  const l = el("label", "settings-check");
  const i = el("input", cls);
  i.type = "checkbox";
  i.checked = checked;
  i.addEventListener("change", () => onChange(i.checked));
  l.append(i, el("span", "", label));
  return l;
}

export function createSettings({ conn, store, overlayRoot = document.getElementById("overlay-root") }) {
  const shutdown = createShutdown({ conn, overlayRoot, confirm });
  let opened = false;

  async function open() {
    if (opened) return;
    opened = true;
    let debug = null;
    let unsub = null;
    await openCustom((dialog, finish) => {
      dialog.classList.add("wide", "settings");
      dialog.appendChild(el("div", "help-title", "Настройки"));
      const body = el("div", "settings-body");
      const prefs = getPrefs();

      const section = (title) => {
        const s = el("section", "settings-section");
        s.appendChild(el("h3", "help-h", title));
        body.appendChild(s);
        return s;
      };

      const look = section("Оформление");
      const themes = el("div", "settings-themes");
      themes.setAttribute("role", "radiogroup");
      for (const [value, label] of [["dark", "Тёмная тема"], ["light", "Светлая тема"]]) {
        const l = el("label", "settings-check");
        const r = el("input", "settings-theme");
        r.type = "radio";
        r.name = "sorter-theme";
        r.value = value;
        r.checked = prefs.theme === value;
        r.addEventListener("change", () => { if (r.checked) setPrefs({ theme: value }); });
        l.append(r, el("span", "", label));
        themes.appendChild(l);
      }
      look.appendChild(themes);
      const fontRow = el("label", "settings-font");
      fontRow.appendChild(el("span", "", "Размер шрифта"));
      const fontSel = el("select", "settings-font-select");
      for (const v of FONT_SCALES) {
        const o = el("option", "", v + " %");
        o.value = String(v);
        fontSel.appendChild(o);
      }
      fontSel.value = String(prefs.fontScale);
      fontSel.addEventListener("change", () => setPrefs({ fontScale: Number(fontSel.value) }));
      fontRow.appendChild(fontSel);
      look.appendChild(fontRow);

      const beh = section("Поведение");
      beh.appendChild(checkbox("settings-random-color", "Случайный цвет новой группы", prefs.randomGroupColor,
        (v) => setPrefs({ randomGroupColor: v })));
      beh.appendChild(checkbox("settings-auto-convert", "Преобразовывать папку при переносе на поле", prefs.autoConvert,
        (v) => setPrefs({ autoConvert: v })));
      const ivLabel = el("label", "scan-interval");
      ivLabel.append("Обновлять каждые ");
      const iv = el("input", "scan-interval-input");
      iv.type = "number";
      iv.min = "1";
      iv.max = "120";
      iv.step = "1";
      ivLabel.append(iv, " мин");
      const showInterval = () => {
        const cur = store.settings().scan_interval_min;
        if (document.activeElement !== iv && cur !== undefined) iv.value = String(cur);
      };
      showInterval();
      iv.addEventListener("change", () => {
        const cur = store.settings().scan_interval_min;
        const v = clampInterval(iv.value);
        if (v === null) {
          iv.value = String(cur ?? "");
          return;
        }
        iv.value = String(v);
        if (v !== cur) {
          conn.send("settings.set", { scan_interval_min: v }).catch((e) => {
            iv.value = String(store.settings().scan_interval_min ?? "");
            showToast(e && e.message ? e.message : String(e), overlayRoot, 6000, "error");
          });
        }
      });
      unsub = store.subscribe(showInterval);
      beh.appendChild(ivLabel);

      const basesSec = section("Базы");
      const bases = buildBasesSection({ conn, confirm, toast: (m) => showToast(m, overlayRoot, 6000, "error") });
      basesSec.appendChild(bases.el);
      bases.refresh();

      const svc = section("Сервис");
      debug = buildDebugPanel({ store, conn, onShutdown: () => shutdown(() => finish(true)) });
      // «Выключить программу» — отдельный пункт раздела, не внутри раскрываемой «Отладки»
      svc.append(debug.button, debug.panel, debug.shutdown);
      dialog.appendChild(body);

      const row = el("div", "modal-buttons help-buttons");
      const close = el("button", "modal-ok settings-close", "Закрыть");
      close.type = "button";
      close.addEventListener("click", () => finish(true));
      row.append(close);
      dialog.appendChild(row);

      const ver = store.serverVersion && store.serverVersion();
      const foot = el("div", "settings-footer", copyrightLine(ver));
      dialog.appendChild(foot);
      if (!ver) {
        conn.send("debug.info")
          .then((i) => { if (i && i.version) foot.textContent = copyrightLine(i.version); })
          .catch(() => {});
      }
      return { ok: () => finish(true), focus: close };
    }, true);
    if (debug) debug.stop();
    if (typeof unsub === "function") unsub();
    opened = false;
  }

  return { open };
}
