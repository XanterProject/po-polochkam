// Свойства файла или папки внутри страницы: данные shell.stat, размер папки по запросу (shell.dirsize).
import { openCustom } from "./modal.js";
import { showToast } from "./toast.js";
import { formatCount, plural } from "./apply.js";
import { displayName, isRenamed } from "./names.js";

const UNITS = ["КБ", "МБ", "ГБ", "ТБ"];
const nf1 = new Intl.NumberFormat("ru-RU", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const ATTR_LABELS = { readonly: "только чтение", hidden: "скрытый", system: "системный", archive: "архивный" };
const DASH = "—";

// ---------- чистые функции ----------

// 0 -> «0 Б», 1536 -> «1,5 КБ»: единицы по-русски, одна цифра после запятой.
export function formatSize(bytes) {
  const n = Number(bytes);
  if (bytes === null || bytes === undefined || !Number.isFinite(n) || n < 0) return DASH;
  if (n < 1024) return `${formatCount(n)} Б`;
  let v = n / 1024;
  let u = 0;
  // 1023,96 КБ округлилось бы до «1024,0 КБ» — переходим к следующей единице
  while (Math.round(v * 10) / 10 >= 1024 && u < UNITS.length - 1) {
    v /= 1024;
    u++;
  }
  return `${nf1.format(v)} ${UNITS[u]}`;
}

// ISO «2026-11-30T14:05:09» (местное время сервера) -> «30.11.2026 14:05»
export function formatDate(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/.exec(String(iso || ""));
  return m ? `${m[3]}.${m[2]}.${m[1]} ${m[4]}:${m[5]}` : DASH;
}

export function attrsText(attrs) {
  const out = (attrs || []).map((a) => ATTR_LABELS[a] || a);
  return out.length ? out.join(", ") : DASH;
}

export const typeText = (st) => (st.kind === "dir" ? "Папка" : st.ext ? st.ext : "Файл");

export function dirsizeText(r) {
  const f = r.files | 0;
  const d = r.dirs | 0;
  return `${formatCount(f)} ${plural(f, "файл", "файла", "файлов")}, ` +
    `${formatCount(d)} ${plural(d, "папка", "папки", "папок")}, ${formatSize(r.size)}`;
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

export function createProps({ store, conn, overlayRoot = document.getElementById("overlay-root") }) {
  const toast = (m) => showToast(m, overlayRoot, 5000, "error");
  const fail = (e) => toast(e && e.message ? e.message : String(e));
  let counter = 0; // номер последнего запроса размера: ответ устаревшего не показываем

  async function open(fileId) {
    if (!store.file(fileId)) return false;
    let st;
    try {
      st = await conn.send("shell.stat", { file_id: fileId });
    } catch (e) {
      fail(e);
      return false;
    }
    const isDir = st.kind === "dir";
    // имя — отображаемое (новое, если элемент переименован; на диске оно появится при «Применить»)
    const item = store.file(fileId);
    const renamed = !!item && isRenamed(item);
    const shownName = renamed ? displayName(item) + " ✎" : st.name;
    let onClose = () => {};
    const done = openCustom((dialog, finish) => {
      dialog.classList.add("props");
      const title = dialog.appendChild(el("div", "props-title", shownName));
      if (renamed) title.title = st.name; // исходное имя
      const grid = el("div", "props-grid");
      const row = (label, valueNode, cls) => {
        grid.appendChild(el("div", "props-label", label));
        const v = typeof valueNode === "string" ? el("div", "props-value " + (cls || ""), valueNode) : valueNode;
        if (typeof valueNode !== "string") v.classList.add("props-value");
        grid.appendChild(v);
        return v;
      };
      const nameEl = row("Имя", shownName, "props-name");
      if (renamed) {
        nameEl.title = st.name;
        row("Исходное имя", st.name, "props-orig-name");
      }
      const pathEl = row("Путь", st.path, "props-path"); // текст выделяется мышью
      pathEl.tabIndex = 0;
      row("Тип", typeText(st), "props-type");
      let sizeBtn = null;
      let sizeBox = null;
      if (isDir) {
        sizeBox = el("div", "props-sizebox");
        const out = el("span", "props-size", DASH);
        const spin = el("span", "props-spinner");
        spin.hidden = true;
        sizeBtn = button("props-dirsize", "Посчитать размер");
        sizeBox.append(out, spin, sizeBtn);
        row("Размер", sizeBox);
        let closed = false;
        let mine = 0;
        sizeBtn.addEventListener("click", () => {
          const id = ++counter;
          mine = id;
          spin.hidden = false;
          sizeBtn.disabled = true;
          out.textContent = "Считаем…";
          conn.send("shell.dirsize", { file_id: fileId }).then(
            (r) => {
              if (closed || mine !== id) return;
              spin.hidden = true;
              sizeBtn.disabled = false;
              sizeBtn.textContent = "Пересчитать";
              out.textContent = dirsizeText(r);
            },
            (e) => {
              if (closed || mine !== id) return;
              spin.hidden = true;
              sizeBtn.disabled = false;
              out.textContent = DASH;
              fail(e);
            },
          );
        });
        // закрытие окна останавливает обход на сервере
        onClose = () => {
          closed = true;
          if (!spin.hidden) conn.send("shell.dirsize.cancel").catch(() => {});
        };
      } else {
        row("Размер", formatSize(st.size), "props-size");
      }
      row("Создан", formatDate(st.ctime), "props-ctime");
      row("Изменён", formatDate(st.mtime), "props-mtime");
      row("Открыт", formatDate(st.atime), "props-atime");
      row("Атрибуты", attrsText(st.attrs), "props-attrs");
      dialog.appendChild(grid);

      const act = (type) => () => conn.send(type, { file_id: fileId }).catch(fail);
      const buttons = el("div", "modal-buttons props-buttons");
      const bOpen = button("props-open", "Открыть");
      const bReveal = button("props-reveal", "Открыть путь");
      const bWin = button("props-win", "Свойства Windows");
      bOpen.addEventListener("click", act("shell.open"));
      bReveal.addEventListener("click", act("shell.reveal"));
      bWin.addEventListener("click", act("shell.properties"));
      const close = button("modal-ok props-close", "Закрыть");
      close.addEventListener("click", () => finish(true));
      buttons.append(bOpen, bReveal, bWin, close);
      dialog.appendChild(buttons);
      return { ok: () => finish(true), focus: close };
    }, true);
    done.then(() => onClose());
    return done;
  }

  return { open };
}
