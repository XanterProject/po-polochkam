// Раздел «Базы» в настройках: текущая база, копии, версии; сброс разметки (новая пустая база).
import { plural, RESET_TEXT, UNAVAILABLE } from "./apply.js";

export { RESET_TEXT, UNAVAILABLE };

const pad = (n) => String(n).padStart(2, "0");

function parts(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?/.exec(String(iso || ""));
  return m ? { d: `${m[3]}.${m[2]}`, t: m[4] !== undefined ? `${m[4]}:${m[5]}` : "" } : null;
}

// «07.12»; нечитаемая дата -> «—»
export function formatDate(iso) {
  const p = parts(iso);
  return p ? p.d : "—";
}

// «07.12 09:14»
export function formatStamp(iso) {
  const p = parts(iso);
  return p ? (p.t ? `${p.d} ${p.t}` : p.d) : "—";
}

const num = (n) => (n === null || n === undefined ? "—" : String(n));

// «создана 07.12, 27 групп, 131 разложено»; нечитаемые счётчики — «—»
export function formatBaseLine(b) {
  const g = b.groups;
  const groups = g === null || g === undefined ? "групп" : plural(g, "группа", "группы", "групп");
  return `создана ${formatDate(b.created)}, ${num(g)} ${groups}, ${num(b.placed)} разложено`;
}

export const restoreText = (at) =>
  `Откатить текущую базу на копию от ${formatStamp(at)}? Текущее состояние сохранится копией.`;

// Подтверждение и сброс. true — сброс выполнен (сервер ответил), false — отказались; ошибки сервера бросаются.
export async function resetBase({ conn, confirm }) {
  if (!(await confirm(RESET_TEXT, { okLabel: "Сбросить" }))) return false;
  await conn.send("bases.reset");
  return true;
}

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function btn(cls, text, onClick) {
  const b = el("button", cls, text);
  b.type = "button";
  b.addEventListener("click", onClick);
  return b;
}

export function buildBasesSection({ conn, confirm, toast }) {
  const root = el("div", "bases");
  const list = el("div", "bases-list");
  // Пока идёт запрос (или вопрос о нём), все кнопки раздела заблокированы: двойной щелчок не пошлёт его дважды.
  // fn возвращает true, если смена базы отправлена: дальше придёт reload, кнопки остаются заблокированными.
  let locked = false;
  const setLocked = (v) => {
    locked = v;
    for (const b of root.querySelectorAll("button")) b.disabled = v;
  };
  const run = async (fn) => {
    if (locked) return;
    setLocked(true);
    let sent = false;
    try {
      sent = await fn();
    } catch (e) {
      toast(e && e.message ? e.message : String(e));
    }
    if (!sent) setLocked(false);
  };
  const reveal = btn("bases-reveal", "Показать папку", () => run(async () => { await conn.send("bases.reveal"); return false; }));
  root.append(reveal, list);

  function render(info) {
    list.textContent = "";
    if (!info || !info.current) return;
    const cur = el("div", "bases-row bases-current");
    cur.append(el("span", "bases-line", `● Текущая — ${formatBaseLine(info.current)}`));
    cur.append(btn("bases-reset", "Сбросить разметку", () => run(() => resetBase({ conn, confirm }))));
    list.appendChild(cur);
    const backups = info.current.backups || [];
    if (backups.length) {
      list.appendChild(el("div", "bases-sub", "Копии:"));
      for (const b of backups) {
        const row = el("div", "bases-row bases-backup");
        row.append(el("span", "bases-line", formatStamp(b.at)));
        row.append(btn("bases-restore", "Откатить", () => run(async () => {
          if (!(await confirm(restoreText(b.at), { okLabel: "Откатить" }))) return false;
          await conn.send("bases.restore", { file: b.file });
          return true;
        })));
        list.appendChild(row);
      }
    }
    for (const v of info.versions || []) {
      const row = el("div", "bases-row bases-version");
      row.append(el("span", "bases-line", `○ Версия — ${formatBaseLine(v)}`));
      row.append(btn("bases-switch", "Переключиться", () => run(async () => { await conn.send("bases.switch", { id: v.id }); return true; })));
      list.appendChild(row);
    }
  }

  async function refresh() {
    try {
      const info = await conn.send("bases.list");
      render(info);
      if (locked) setLocked(true);
    } catch (e) {
      list.textContent = "";
      list.appendChild(el("div", "bases-sub", e && e.message ? e.message : UNAVAILABLE));
      reveal.hidden = true;
    }
  }

  return { el: root, refresh };
}
