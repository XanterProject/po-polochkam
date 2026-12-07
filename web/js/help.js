// Справка (кнопка «?»): жесты, клавиши и правила «Применить». Панель «Отладка» и «Выключить программу»
// живут в окне настроек и берут отсюда готовые части (buildDebugPanel, createShutdown).
import { openCustom, confirm } from "./modal.js";
import { showToast } from "./toast.js";
import { formatCount, plural } from "./apply.js";

// Тексты описывают текущее поведение интерфейса; при изменении жестов правьте здесь.
export const HELP_SECTIONS = [
  {
    title: "Полотно",
    items: [
      "Тяните пустое место левой или средней кнопкой — полотно сдвигается. Колесо мыши — масштаб вокруг курсора.",
      "Двойной клик по пустому месту — новая группа (программа спросит название).",
      "Клик по пустому месту снимает выделение. Фон в клетку помогает ориентироваться при сдвиге.",
      "Шапка группы: клик — свернуть или развернуть; перетаскивание — переместить. Бросьте шапку на другую группу — станет её подгруппой, на пустое место — группой верхнего уровня.",
      "Правый край, нижний край и угол группы можно тянуть — меняется размер; карточки перестраиваются под ширину. Меньше минимального размера не уменьшить.",
      "Группа, в которой больше 50 файлов, сворачивается сама, пока вы её не развернёте.",
      "При сильном уменьшении карточки заменяются упрощённой сводкой — приблизьте полотно, чтобы увидеть файлы.",
      "Двойной клик по карточке файла или папки открывает окно свойств.",
      "Файл или папка, брошенные на пустое место полотна, остаются нераспределёнными (при «Применить» уйдут в «Не распределённое»), но лежат карточкой на этом месте.",
    ],
  },
  {
    title: "Панель и дерево",
    items: [
      "Справа — панель «Нераспределённые»: дерево источников. Строку источника можно свернуть кликом; кнопка в заголовке панели прячет её целиком.",
      "Папку раскрывают стрелкой слева или двойным кликом: содержимое читается в этот момент. Нераскрытые папки программа не читает.",
      "Поиск ищет только по уже открытым папкам. Под полем — счётчик нераспределённых элементов.",
      "Папку можно перетащить на полотно целиком — она переедет со всем содержимым как есть. Из раскрытой папки можно забирать файлы и подпапки по отдельности.",
      "Нераспределённые папки: нераскрытая папка при «Применить» уходит в «Не распределённое» целиком; раскрытая папка обрабатывается по своему содержимому; папка, опустевшая после того как из неё забрали всё, удаляется (в «!УДАЛЕНИЕ!» она не попадает).",
      "Источники и назначение выбираются в верхней панели. Скан обновляет дерево сам; «Обновить сейчас» запускает его вручную, интервал задаётся в «Настройках».",
    ],
  },
  {
    title: "Выделение",
    items: [
      "Клик по карточке или строке выделяет её. Ctrl+клик добавляет или снимает один элемент. Shift+клик в панели выделяет диапазон от последнего выбранного.",
      "Shift+перетаскивание по пустому месту полотна рисует рамку выделения; с Ctrl рамка добавляется к текущему выделению.",
      "Esc снимает выделение. Выделенное переносится пачкой: потяните любую из выделенных карточек.",
    ],
  },
  {
    title: "Перетаскивание",
    items: [
      "Карточку или строку дерева бросают на группу — элемент ложится в неё; на пустое место полотна — остаётся нераспределённым и лежит там карточкой; на панель справа — возвращается в нераспределённые.",
      "Esc во время перетаскивания отменяет его, ничего не меняя.",
      "Ярлык группы перетаскивается в другую группу. Тег, брошенный на карточку, группу или выделенные файлы, назначается им.",
      "На диске ничего не меняется, пока вы не подтвердите «Применить».",
    ],
  },
  {
    title: "Меню и клавиши",
    items: [
      "Правый клик по карточке, группе, ярлыку или тегу открывает меню. Пункты выбираются мышью, цифрами 1–9, стрелками и Enter; Esc закрывает меню.",
      "Меню файла: открыть файл, открыть путь, свойства, переименовать, сбросить в нераспределённое, копировать путь и последним, за чертой, — удалить (карточка уходит в группу «!УДАЛЕНИЕ!», сам файл удаляется только при «Применить»). Меню папки: «Открыть путь» вместо «Открыть файл», у папки на полотне, видной в дереве, первым пунктом — «Показать в дереве». В дереве «Сбросить в нераспределённое» нет: там элементы и так нераспределённые.",
      "«Переименовать» (или F2, когда выделен один элемент) задаёт новое имя файла или папки; у файла сразу выделено имя без расширения. На диске имя меняется только при «Применить», до этого рядом с именем стоит «✎», а подсказка на нём показывает исходное имя.",
      "«Преобразовать в группу» есть у папки, лежащей на полотне (в группе или на пустом месте): папка становится группой с тем же именем, а её файлы и подпапки — элементами этой группы. Действие необратимо, в дерево папка не возвращается. Получившуюся группу можно переименовать или расформировать, как любую другую.",
      "Меню группы: подгруппа, переименование, цвет, ярлык, расформировать, свернуть. Пустая группа расформировывается без вопросов, непустая — с подтверждением.",
      "В окнах Enter подтверждает, Esc отменяет. В опасных окнах Enter не подтверждает: нажмите кнопку подтверждения мышью.",
    ],
  },
  {
    title: "Теги",
    items: [
      "Кнопка «+» создаёт тег. Тег с рамкой пока не назначен ни одной папке. «Ещё N» раскрывает полный список.",
      "Тег перетаскивают на группу (чтобы пометить папку) или на файлы. Крестик на метке карточки снимает тег.",
      "Правый клик по тегу — «Изменить» (переименовать) или «Удалить» (тег снимается со всех папок и файлов).",
    ],
  },
  {
    title: "Опрос",
    items: [
      "Кнопка «Опрос» в панели показывает нераспределённые файлы по одному, по алфавиту.",
      "Введите тег папки (подсказки появляются по первым буквам) и нажмите Enter: если у тега одна папка — файл уходит в неё сразу; если несколько — выберите из списка; если тег ещё не назначен, предлагаются все папки, и выбранной присваивается тег.",
      "Цепочка тегов через запятую («Лицензии, Эдиус») ведёт во вложенную папку: каждый следующий тег ищется внутри предыдущего. Если вложенной папки ещё нет, опрос предложит создать недостающие подгруппы (с такими же тегами); если подходящих родителей несколько — спросит, где создавать.",
      "«Разобрать папку» (Alt+R) у папки ставит её содержимое в очередь опроса следующим, а саму папку убирает из очереди.",
      "«Пропустить» оставляет файл нераспределённым, «Открыть» и «Свойства» работают с текущим файлом. Esc закрывает опрос.",
    ],
  },
  {
    title: "Применить",
    items: [
      "Сначала программа показывает, сколько файлов и папок будет перемещено; продолжить можно только после подтверждения. До этого на диске ничего не меняется.",
      "Элементы группы переезжают в «Назначение\\путь группы\\имя». Помеченные на удаление — в «Назначение\\!УДАЛЕНИЕ!». Нераспределённое — в «Назначение\\Не распределённое» с сохранением вложенности. Для ярлыков групп создаются файлы-ярлыки .lnk.",
      "Нераскрытая нераспределённая папка переезжает в «Не распределённое» целиком, раскрытая разбирается по содержимому, а опустевшая папка удаляется.",
      "Если папка назначения лежит внутри папки-источника, которая переносилась бы целиком, такая папка не переносится — об этом предупредит окно подтверждения.",
      "Ничего не перезаписывается: при совпадении имён добавляется « (2)», « (3)» (у файлов и у папок), папки не сливаются. Повторное «Применить» не трогает то, что уже на месте.",
      "Если применение прервалось (сбой, закрытое окно), программа при следующем запуске предложит продолжить или отменить его.",
    ],
  },
];

const DASH = "—";

// ---------- чистые функции для панели «Отладка» ----------

function stamp(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}:\d{2}:\d{2})/.exec(String(iso || ""));
  return m ? `${m[4]} (${m[3]}.${m[2]}.${m[1]})` : DASH;
}

// info — ответ debug.info (или null), ctx: {connected, items, visibleUnsorted, scan:{running,scanned}}
export function debugRows(info, ctx) {
  const scan = (info && info.scan) || ctx.scan || {};
  const running = !!scan.running;
  const last = info && info.scan.last_finished ? stamp(info.scan.last_finished) : "ещё не заканчивался";
  const scanText = running
    ? `идёт, просмотрено ${formatCount(scan.scanned)}`
    : `не идёт; последний закончился: ${last}`;
  const pend = info && info.pending_run;
  const left = pend ? pend.remaining | 0 : 0;
  return [
    ["Соединение", ctx.connected ? "установлено" : "потеряно"],
    ["Скан", scanText],
    ["Элементов в базе", formatCount(ctx.items)],
    ["Применение", info ? (info.applying ? "идёт" : "не идёт") : DASH],
    ["Прерванный запуск", info
      ? (pend ? `есть, осталось ${formatCount(left)} ${plural(left, "операция", "операции", "операций")}` : "нет")
      : DASH],
    ["Нераспределённых видимых", formatCount(ctx.visibleUnsorted)],
    ["Версия схемы БД", info ? String(info.schema_version) : DASH],
  ];
}

export const SHUTDOWN_TEXT = "Программа выключена. Можно закрыть вкладку.";
export const SHUTDOWN_CONFIRM =
  "Выключить программу? Сервер остановится и страница перестанет работать; запустить её снова можно через run.bat. " +
  "Файлы на диске не затрагиваются.";

// ---------- ошибки страницы (JS): живут в памяти страницы, показываются в «Отладке» ----------
const pageErrors = [];
const PAGE_ERRORS_MAX = 200;

// Как на сервере: местное время, ISO без пояса, до секунд («2026-12-07T09:14:05»).
export function localIso(d = new Date()) {
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

export function addPageError(message, path = null, now = new Date()) {
  const text = String(message || "");
  const last = pageErrors[0];
  if (last && last.message === text && last.path === path) return;
  pageErrors.unshift({ at: localIso(now), source: "страница", message: text, path });
  if (pageErrors.length > PAGE_ERRORS_MAX) pageErrors.length = PAGE_ERRORS_MAX;
}

export function pageErrorItems() {
  return pageErrors.slice();
}

// Серверные ошибки и ошибки страницы одним списком, новые сверху (время — ISO, сравнение строк).
export function mergeErrors(server, page) {
  return [...(server || []), ...(page || [])].sort((a, b) => (String(a.at).slice(0, 19) < String(b.at).slice(0, 19) ? 1 : String(a.at).slice(0, 19) > String(b.at).slice(0, 19) ? -1 : 0));
}

function errorStamp(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}:\d{2}:\d{2})/.exec(String(iso || ""));
  return m ? `${m[4]} (${m[3]}.${m[2]}.${m[1]})` : "";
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

// Панель «Отладка»: кнопка-переключатель и сама панель (таблица + «Выключить программу»).
// onShutdown вызывается по нажатию «Выключить программу». stop() гасит опрос сервера.
export function buildDebugPanel({ store, conn, onShutdown }) {
  const button_ = button("help-debug-btn", "Отладка");
  button_.setAttribute("aria-expanded", "false");
  const panel = el("div", "help-debug");
  panel.hidden = true;
  const table = el("div", "help-debug-grid");
  // кнопка выключения возвращается отдельно (shutdown): её ставят прямо в раздел, вне панели
  const down = button("help-shutdown modal-ok danger", "Выключить программу");
  const errBox = el("div", "debug-errors");
  const errHead = el("div", "debug-errors-head");
  errHead.appendChild(el("strong", "", "Ошибки"));
  const logBtn = button("debug-open-log", "Открыть журнал");
  errHead.appendChild(logBtn);
  const errList = el("div", "debug-errors-list");
  errBox.append(errHead, errList);
  panel.append(table, errBox);
  let logDir = null;
  logBtn.addEventListener("click", () => {
    if (!logDir) return;
    conn.send("debug.reveal_log").catch((e) =>
      showToast(e && e.message ? e.message : String(e), document.getElementById("overlay-root") || document.body, 5000, "error"));
  });
  function paintErrors(items) {
    errList.textContent = "";
    if (!items.length) {
      errList.appendChild(el("div", "debug-errors-empty", "Ошибок нет"));
      return;
    }
    for (const it of items) {
      const row = el("div", "debug-err");
      row.appendChild(el("div", "debug-err-meta", `${errorStamp(it.at)} · ${it.source}${it.path ? " · " + it.path : ""}`));
      row.appendChild(el("div", "debug-err-msg", it.message));
      errList.appendChild(row);
    }
  }
  let timer = null;
  let seq = 0;
  function paint(info) {
    table.textContent = "";
    const rows = debugRows(info, {
      connected: conn.isReady ? conn.isReady() : true,
      items: store.files().length,
      visibleUnsorted: store.unsortedVisibleCount(),
      scan: store.scan(),
    });
    for (const [k, v] of rows) {
      table.appendChild(el("div", "help-debug-k", k));
      table.appendChild(el("div", "help-debug-v", v));
    }
  }
  async function refresh() {
    const id = ++seq;
    let info = null;
    try {
      info = await conn.send("debug.info");
    } catch {
      info = null; // нет связи — покажем то, что известно клиенту
    }
    let errs = [];
    try {
      const r = await conn.send("debug.errors");
      errs = (r && r.items) || [];
    } catch {
      errs = [];
    }
    if (id === seq && !panel.hidden) {
      paint(info);
      if (info && info.log_dir) logDir = info.log_dir;
      logBtn.disabled = !logDir;
      paintErrors(mergeErrors(errs, pageErrors));
    }
  }
  function stop() {
    clearInterval(timer);
    timer = null;
  }
  button_.addEventListener("click", () => {
    panel.hidden = !panel.hidden;
    button_.setAttribute("aria-expanded", String(!panel.hidden));
    stop();
    if (!panel.hidden) {
      paint(null);
      paintErrors(mergeErrors([], pageErrors));
      if (panel.scrollIntoView) panel.scrollIntoView({ block: "nearest" });
      refresh();
      timer = setInterval(refresh, 2000);
    }
  });
  down.addEventListener("click", () => onShutdown());
  return { button: button_, panel, shutdown: down, stop };
}

// «Выключить программу»: подтверждение, app.shutdown, экран «выключена». Возвращает async (closeParent).
export function createShutdown({ conn, overlayRoot = document.getElementById("overlay-root"), confirm: ask = confirm }) {
  const toast = (m) => showToast(m, overlayRoot, 5000, "error");
  function showShutdown() {
    const old = document.getElementById("fatal-error");
    if (old) old.remove();
    const s = el("div", "shutdown-screen", SHUTDOWN_TEXT);
    s.id = "shutdown-screen";
    s.setAttribute("role", "alert");
    overlayRoot.appendChild(s);
  }
  return async function shutdown(closeParent = () => {}) {
    if (!(await ask(SHUTDOWN_CONFIRM, { danger: true, okLabel: "Выключить" }))) return;
    try {
      await conn.send("app.shutdown");
    } catch (e) {
      return toast(e && e.message ? e.message : String(e));
    }
    if (conn.stop) conn.stop(); // сервер завершается: переподключаться не нужно
    closeParent();
    showShutdown();
  };
}

export function createHelp({ overlayRoot = document.getElementById("overlay-root") } = {}) {
  let opened = false;

  async function open() {
    if (opened) return;
    opened = true;
    await openCustom((dialog, finish) => {
      dialog.classList.add("wide", "help");
      dialog.appendChild(el("div", "help-title", "Справка"));
      const body = el("div", "help-body");
      for (const sec of HELP_SECTIONS) {
        const s = el("section", "help-section");
        s.appendChild(el("h3", "help-h", sec.title));
        const ul = el("ul");
        for (const t of sec.items) ul.appendChild(el("li", "", t));
        s.appendChild(ul);
        body.appendChild(s);
      }
      dialog.appendChild(body);

      const row = el("div", "modal-buttons help-buttons");
      const close = button("modal-ok help-close", "Закрыть");
      close.addEventListener("click", () => finish(true));
      row.append(close);
      dialog.append(row);
      return { ok: () => finish(true), focus: close };
    }, true);
    opened = false;
  }

  return { open };
}
