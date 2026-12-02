// Режим опроса: полноэкранный слой, файлы по очереди, тег -> папка. Прогресс не сохраняется.
import { suggest, resolve, resolveChain, parseChain, replaceLast, lastSegment, middleEllipsis, queueIds, itemTitle } from "./quizmatch.js";
import { isRenamed } from "./names.js";
import { buildGroupPaths, confirm as confirmModal } from "./modal.js";
import { newGroupColor } from "./prefs.js";
import { showToast } from "./toast.js";

const FOCUSABLE = 'button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])';

function animMs() {
  const v = getComputedStyle(document.documentElement).getPropertyValue("--t-med").trim();
  const n = parseFloat(v);
  if (!Number.isFinite(n)) return 220;
  return /\ds$/.test(v) && !/ms$/.test(v) ? n * 1000 : n;
}

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
function btn(cls, text) {
  const b = el("button", cls, text);
  b.type = "button";
  return b;
}

// Ждёт, пока условие по store станет истинным (ack приходит раньше patch), но не дольше ms.
function untilStore(store, cond, ms = 3000) {
  return new Promise((resolve) => {
    if (cond()) return resolve(true);
    let off = null;
    const done = (v) => {
      clearTimeout(timer);
      if (off) off();
      resolve(v);
    };
    const timer = setTimeout(() => done(cond()), ms);
    off = store.subscribe(() => cond() && done(true));
  });
}

// assignFiles — оптимистичный перенос из dnd.js (с откатом и тостом).
export function createQuiz({ store, conn, canvas, assignFiles, props, sidebar, overlayRoot = document.getElementById("overlay-root") }) {
  let closeCurrent = null; // функция закрытия открытого опроса (null — закрыт)

  function open() {
    if (closeCurrent) return;
    const queue = queueIds(store.unsortedVisible()); // «Разобрать папку» меняет очередь на ходу
    let idx = 0;
    let busy = false; // идёт запрос к серверу — повторный Enter игнорируется
    let list = null; // {el, items, cur, tag, attach, onPick?}
    let sugg = { items: [], cur: -1 };
    const prevFocus = document.activeElement;
    const toast = (e) => showToast(e && e.message ? e.message : String(e), overlayRoot);

    // ---------- DOM ----------
    const root = el("div", "quiz");
    root.setAttribute("role", "dialog");
    root.setAttribute("aria-modal", "true");
    root.setAttribute("aria-label", "Опрос");
    const panel = el("div", "quiz-panel");
    const head = el("div", "quiz-head");
    const counter = el("span", "quiz-counter");
    const closeBtn = btn("quiz-close", "Закрыть (Esc)");
    head.append(counter, closeBtn);
    const body = el("div", "quiz-body");
    panel.append(head, body);
    const tip = el("div", "quiz-tip");
    root.append(panel, tip);

    const nameEl = el("div", "quiz-name");
    const pathEl = el("div", "quiz-path");
    const chipsEl = el("div", "quiz-chips");
    const actions = el("div", "quiz-actions");
    const openBtn = btn("quiz-open", "Открыть");
    const propsBtn = btn("quiz-props", "Свойства");
    const revealBtn = btn("quiz-reveal", "Показать в папках");
    const skipBtn = btn("quiz-skip", "Пропустить");
    const breakBtn = btn("quiz-breakdown", "Разобрать папку (Alt+R)");
    breakBtn.title = "Пропустить папку и поставить её содержимое в очередь следующим";
    actions.append(openBtn, propsBtn, revealBtn, skipBtn, breakBtn);
    const tagRow = el("div", "quiz-tagrow");
    const input = el("input", "quiz-input");
    input.type = "text";
    input.placeholder = "Тег папки";
    input.setAttribute("aria-label", "Тег");
    input.autocomplete = "off";
    const suggEl = el("div", "quiz-sugg");
    suggEl.hidden = true;
    const confirmBtn = btn("quiz-confirm", "Подтвердить (Enter)");
    tagRow.append(input, suggEl, confirmBtn);
    const listHost = el("div", "quiz-listhost");
    const doneEl = el("div", "quiz-done");
    const doneText = el("div", "quiz-done-text", "Готово — файлы закончились");
    const doneBtn = btn("quiz-done-close", "Закрыть");
    doneEl.append(doneText, doneBtn);
    body.append(nameEl, pathEl, chipsEl, actions, tagRow, listHost, doneEl);

    // ---------- путь с обрезкой середины ----------
    const measureCtx = document.createElement("canvas").getContext("2d");
    let fullPath = "";
    function fitPath() {
      const cs = getComputedStyle(pathEl);
      measureCtx.font = `${cs.fontStyle} ${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
      const w = pathEl.clientWidth;
      pathEl.textContent = w > 0 ? middleEllipsis(fullPath, (s) => measureCtx.measureText(s).width <= w) : fullPath;
    }
    pathEl.addEventListener("mouseenter", () => {
      tip.textContent = fullPath;
      const r = pathEl.getBoundingClientRect();
      tip.style.left = r.left + "px";
      tip.style.top = r.bottom + 4 + "px";
      tip.style.maxWidth = Math.max(240, window.innerWidth - r.left - 16) + "px";
      tip.classList.add("show");
    });
    pathEl.addEventListener("mouseleave", () => tip.classList.remove("show"));
    const onResize = () => {
      if (current()) fitPath();
      placeSugg();
    };
    body.addEventListener("scroll", () => placeSugg()); // список fixed — следует за полем при прокрутке тела
    window.addEventListener("resize", onResize);

    // ---------- состояние файла ----------
    const current = () => (idx < queue.length ? store.file(queue[idx]) : null);
    // тот же элемент (patch заменяет объект в store — сравниваем по id)
    const isCurrent = (f) => idx < queue.length && queue[idx] === f.id;

    function renderChips() {
      const f = current();
      const tags = f ? store.fileTags(f.id) : [];
      const sig = tags.map((t) => t.id + ":" + t.name).join("|");
      if (chipsEl._sig === sig) return;
      chipsEl._sig = sig;
      chipsEl.textContent = "";
      for (const t of tags) chipsEl.appendChild(el("span", "tag tag--chip quiz-chip", t.name));
    }

    function show() {
      closeList();
      tip.classList.remove("show");
      // файл ушёл/распределён в другом месте — пропускаем молча
      while (idx < queue.length) {
        const f = store.file(queue[idx]);
        if (f && !store.isPlaced(f.id)) break;
        idx++;
      }
      const f = current();
      body.classList.toggle("is-done", !f);
      if (!f) {
        counter.hidden = true;
        hideSugg();
        setTimeout(() => doneBtn.focus(), 0);
        return;
      }
      counter.hidden = false;
      counter.textContent = `${idx + 1} / ${queue.length}`;
      breakBtn.hidden = f.kind !== "dir";
      nameEl.textContent = itemTitle(f);
      nameEl.title = isRenamed(f) ? f.name : ""; // исходное имя
      fullPath = f.path;
      fitPath();
      chipsEl._sig = null;
      renderChips();
      input.value = "";
      hideSugg();
      input.focus();
    }

    // ---------- автодополнение ----------
    function hideSugg() {
      sugg = { items: [], cur: -1 };
      suggEl.hidden = true;
      suggEl.textContent = "";
    }
    function renderSugg() {
      const items = suggest(input.value, store.tags());
      // единственный подсказанный тег, равный последнему сегменту ввода, не показываем
      const last = lastSegment(input.value).trim().toLowerCase();
      const exact = items.length === 1 && items[0].name.toLowerCase() === last;
      sugg = { items: exact ? [] : items, cur: -1 };
      suggEl.textContent = "";
      suggEl.hidden = !sugg.items.length;
      for (const t of sugg.items) {
        const b = btn("quiz-sugg-item", t.name);
        b.dataset.tag = t.id;
        b.tabIndex = -1;
        b.addEventListener("mousedown", (e) => e.preventDefault()); // не уводить фокус из поля
        b.addEventListener("click", () => {
          input.value = replaceLast(input.value, t.name);
          hideSugg();
          input.focus();
        });
        suggEl.appendChild(b);
      }
      placeSugg();
    }
    // выпадающий список — fixed: тело опроса прокручивается и обрезало бы absolute-список
    function placeSugg() {
      if (suggEl.hidden) return;
      const r = input.getBoundingClientRect();
      suggEl.style.left = Math.max(8, r.left) + "px";
      const below = innerHeight - r.bottom - 12;
      const above = r.top - 12;
      if (below < 110 && above > below) { // внизу тесно — открываем над полем
        suggEl.style.top = "auto";
        suggEl.style.bottom = innerHeight - r.top + 4 + "px";
        suggEl.style.maxHeight = Math.max(40, above) + "px";
      } else {
        suggEl.style.bottom = "auto";
        suggEl.style.top = r.bottom + 4 + "px";
        suggEl.style.maxHeight = Math.max(40, below) + "px";
      }
    }
    function markSugg() {
      [...suggEl.children].forEach((n, i) => n.classList.toggle("focus", i === sugg.cur));
      const n = suggEl.children[sugg.cur];
      if (n && n.scrollIntoView) n.scrollIntoView({ block: "nearest" });
    }
    input.addEventListener("input", renderSugg);

    // ---------- список папок ----------
    function closeList() {
      if (!list) return false;
      list.el.remove();
      if (list.head) list.head.remove();
      list = null;
      return true;
    }
    function markList() {
      [...list.el.children].forEach((n, i) => n.classList.toggle("focus", i === list.cur));
      const n = list.el.children[list.cur];
      if (n && n.scrollIntoView) n.scrollIntoView({ block: "nearest" });
    }
    // heading — заголовок над списком (вне listbox: индексы детей = индексы групп)
    function openList(groups, tag, attach, onPick = null, heading = null) {
      closeList();
      const paths = new Map(buildGroupPaths(store.groups()).map((p) => [p.id, p.path]));
      const box = el("div", "quiz-list");
      box.setAttribute("role", "listbox");
      box.tabIndex = 0;
      const head = heading ? el("div", "quiz-list-head", heading) : null;
      if (head) {
        head.id = `quiz-list-head-${Date.now()}`;
        box.setAttribute("aria-labelledby", head.id);
        listHost.appendChild(head);
      }
      list = { el: box, head, items: groups.map((g) => g.id), cur: 0, tag, attach, onPick };
      for (const g of groups) {
        const b = btn("group-item quiz-group", paths.get(g.id) || g.name);
        b.dataset.id = g.id;
        b.tabIndex = -1;
        b.setAttribute("role", "option");
        b.addEventListener("click", () => pickGroup(g.id));
        box.appendChild(b);
      }
      listHost.appendChild(box);
      hideSugg();
      markList();
      box.focus();
    }
    function pickGroup(gid) {
      const f = current();
      if (!f || !list) return;
      const { tag, attach, onPick } = list;
      if (onPick) {
        closeList();
        return onPick(gid);
      }
      assignFiles([f.id], gid);
      if (attach && tag) conn.send("tag.attach", { tag_id: tag.id, target: "group", ids: [gid] }).catch(toast);
      idx++;
      show();
    }

    // ---------- подтверждение ----------
    function setBusy(v) {
      busy = v;
      input.disabled = v;
      confirmBtn.disabled = v;
      breakBtn.disabled = v;
    }
    async function confirm() {
      const f = current();
      const raw = input.value.trim();
      if (!f || !raw || busy || list) return;
      // цепочка «A, B, C» (тег с запятой в имени, введённый целиком, остаётся одиночным);
      // «Тег, » — это просто «Тег», а одни запятые — пустой ввод
      const segs = parseChain(raw);
      const whole = store.tags().some((t) => t.name.trim().toLowerCase() === raw.toLowerCase());
      if (!whole && !segs.length) return;
      if (segs.length > 1 && !whole) return confirmChain(f, segs);
      const text = whole ? raw : segs[0];
      let r = resolve(text, store);
      if (!r.tag) {
        setBusy(true);
        let ok = false;
        try {
          await conn.send("tag.create", { name: text });
          ok = await untilStore(store, () => resolve(text, store).tag !== null);
        } catch (e) {
          setBusy(false);
          toast(e);
          if (closeCurrent) input.focus();
          return;
        }
        setBusy(false);
        if (!closeCurrent || !isCurrent(f)) return;
        input.focus();
        if (!ok) return toast(new Error("Нет ответа от сервера"));
        r = resolve(text, store);
      }
      if (r.mode === "single") {
        assignFiles([f.id], r.groups[0].id);
        idx++;
        show();
      } else {
        openList(r.groups, r.tag, r.mode === "all");
      }
    }

    // ---------- цепочка тегов ----------
    function assignAndNext(f, gid) {
      assignFiles([f.id], gid);
      idx++;
      show();
    }
    function confirmChain(f, segs) {
      const r = resolveChain(segs, store);
      if (r.mode === "single") return assignAndNext(f, r.groups[0].id);
      if (r.mode === "choose") return openList(r.groups, r.tag, false);
      const { parents, missing } = r.create;
      if (parents.length > 1) {
        const name = (tagByName(missing[0]) || { name: missing[0] }).name;
        return openList(parents, null, false, (gid) => createChain(f, gid, missing), `Где создать „${name}“?`);
      }
      createChain(f, parents.length ? parents[0].id : null, missing);
    }
    const sameName = (a, b) => a.trim().toLowerCase() === b.trim().toLowerCase(); // как casefold на сервере
    const tagByName = (name) => store.tags().find((t) => sameName(t.name, name)) || null;
    const childByName = (pid, name) =>
      store.childGroups(pid).find((g) => g.kind !== "trash" && sameName(g.name, name)) || null;
    // Недостающие уровни: подтверждение, затем для каждого — взять одноимённую подгруппу или создать
    // (названа тегом, случайный цвет), найти или создать тег и привязать его. Элемент — в последнюю.
    async function createChain(f, parentId, missing) {
      const names = missing.map((m) => (tagByName(m) || { name: m }).name);
      const paths = new Map(buildGroupPaths(store.groups()).map((p) => [p.id, p.path]));
      const chain = names.join(" / ");
      const many = names.length > 1;
      const tagsText = (many ? "с тегами " : "с тегом ") + names.join(", ");
      const text =
        parentId === null
          ? `Создать ${many ? "группы" : "группу"} „${chain}“ на верхнем уровне (${tagsText})?`
          : `Создать ${many ? "подгруппы" : "подгруппу"} „${chain}“ в „${paths.get(parentId) || ""}“ (${tagsText})?`;
      setBusy(true);
      const ok = await confirmModal(text, { okLabel: "Создать" });
      const alive = () => closeCurrent && isCurrent(f);
      if (!ok || !alive()) {
        setBusy(false);
        if (closeCurrent) input.focus();
        return;
      }
      const noAnswer = () => new Error("Нет ответа от сервера");
      let pid = parentId;
      try {
        for (const name of names) {
          const p = pid;
          let g = childByName(p, name);
          if (!g) {
            // группа верхнего уровня — в центр видимой части полотна (подгруппы раскладывает сервер)
            const at = p === null && canvas && canvas.viewCenter ? canvas.viewCenter() : { x: 0, y: 0 };
            await conn.send("group.create", { name, parent_id: p, x: at.x, y: at.y, color: newGroupColor() });
            if (!(await untilStore(store, () => childByName(p, name)))) throw noAnswer();
            g = childByName(p, name);
          }
          let t = tagByName(name);
          if (!t) {
            await conn.send("tag.create", { name });
            if (!(await untilStore(store, () => tagByName(name)))) throw noAnswer();
            t = tagByName(name);
          }
          if (!(g.tags || []).includes(t.id)) await conn.send("tag.attach", { tag_id: t.id, target: "group", ids: [g.id] });
          pid = g.id;
        }
      } catch (e) {
        setBusy(false);
        toast(e);
        if (closeCurrent) input.focus();
        return;
      }
      setBusy(false);
      if (!alive()) return;
      assignAndNext(f, pid);
    }

    // ---------- «Разобрать папку» ----------
    // Дети папки (нераспределённые, по алфавиту) встают в очередь сразу за ней, сама папка из очереди убирается.
    async function breakdown() {
      const f = current();
      if (!f || f.kind !== "dir" || busy || list) return;
      if (!f.loaded) {
        setBusy(true);
        let ok = false;
        try {
          await conn.send("tree.expand", { file_id: f.id });
          // ack приходит раньше patch с детьми
          ok = await untilStore(store, () => !!(store.file(f.id) || {}).loaded);
        } catch (e) {
          setBusy(false);
          toast(e);
          if (closeCurrent) input.focus();
          return;
        }
        setBusy(false);
        if (!closeCurrent || !isCurrent(f)) return;
        if (!ok) {
          input.focus();
          return toast(new Error("Нет ответа от сервера"));
        }
      }
      const kids = store.children(f.id).filter((k) => !store.isPlaced(k.id) && !store.isConvertedHidden(k.id));
      const ids = queueIds(kids);
      const move = new Set(ids);
      // дети, уже стоящие в очереди (папка была раскрыта в дереве), переезжают за папку
      for (let i = queue.length - 1; i >= 0; i--) {
        if (move.has(queue[i])) {
          queue.splice(i, 1);
          if (i < idx) idx--;
        }
      }
      queue.splice(idx, 1, ...ids);
      if (!ids.length) showToast("Папка пуста", overlayRoot);
      show();
    }

    // ---------- клавиши ----------
    const isBtn = (t) => t && t.tagName === "BUTTON" && root.contains(t);
    function onKey(e) {
      // поверх опроса открыто окно (свойства) — клавиши принадлежат ему
      if (document.querySelector(".modal-backdrop.open")) return;
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        if (closeList()) input.focus();
        else close();
        return;
      }
      if (list && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
        e.preventDefault();
        e.stopPropagation();
        list.cur = (list.cur + (e.key === "ArrowDown" ? 1 : -1) + list.items.length) % list.items.length;
        markList();
        return;
      }
      if (list && e.key === "Enter") {
        if (isBtn(e.target) && !e.target.classList.contains("quiz-group")) return; // кнопка — как обычно
        e.preventDefault();
        e.stopPropagation();
        pickGroup(list.items[list.cur]);
        return;
      }
      if (!list && e.target === input && sugg.items.length && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
        e.preventDefault();
        e.stopPropagation();
        const n = sugg.items.length;
        sugg.cur = sugg.cur < 0 ? (e.key === "ArrowDown" ? 0 : n - 1) : (sugg.cur + (e.key === "ArrowDown" ? 1 : -1) + n) % n;
        markSugg();
        return;
      }
      if (!list && e.altKey && !e.ctrlKey && !e.metaKey && e.code === "KeyR") {
        e.preventDefault();
        e.stopPropagation();
        breakdown();
        return;
      }
      if (!list && e.key === "Enter") {
        if (isBtn(e.target)) return;
        e.preventDefault();
        e.stopPropagation();
        if (sugg.cur >= 0 && sugg.items[sugg.cur]) input.value = replaceLast(input.value, sugg.items[sugg.cur].name);
        hideSugg();
        confirm();
        return;
      }
      if (e.key === "Tab") {
        const items = [...root.querySelectorAll(FOCUSABLE)].filter((n) => n.offsetParent !== null);
        if (!items.length) return;
        const first = items[0];
        const last = items[items.length - 1];
        const inside = root.contains(document.activeElement);
        if (e.shiftKey && (!inside || document.activeElement === first)) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && (!inside || document.activeElement === last)) {
          e.preventDefault();
          first.focus();
        }
      }
    }

    // ---------- кнопки ----------
    const shell = (type) => () => {
      const f = current();
      if (f) conn.send(type, { file_id: f.id }).catch(toast);
    };
    openBtn.addEventListener("click", shell("shell.open"));
    propsBtn.addEventListener("click", () => {
      const f = current();
      if (f && props) props.open(f.id);
    });
    revealBtn.addEventListener("click", () => {
      const f = current();
      if (!f) return;
      const id = f.id;
      close();
      if (sidebar) sidebar.reveal(id);
    });
    skipBtn.addEventListener("click", () => {
      if (!current()) return;
      idx++;
      show();
    });
    breakBtn.addEventListener("click", breakdown);
    confirmBtn.addEventListener("click", confirm);
    closeBtn.addEventListener("click", () => close());
    doneBtn.addEventListener("click", () => close());

    const unsub = store.subscribe(() => {
      if (current()) renderChips();
    });

    function close() {
      if (!closeCurrent) return;
      closeCurrent = null;
      document.removeEventListener("keydown", onKey, true);
      window.removeEventListener("resize", onResize);
      unsub();
      canvas.resume();
      root.classList.remove("open");
      setTimeout(() => root.remove(), animMs());
      if (prevFocus && prevFocus.focus && document.contains(prevFocus)) prevFocus.focus();
    }

    closeCurrent = close;
    document.addEventListener("keydown", onKey, true);
    canvas.pause();
    overlayRoot.appendChild(root);
    show();
    requestAnimationFrame(() => {
      root.classList.add("open");
      if (current()) fitPath(); // ширина известна только после вставки
    });
  }

  return { open, close: () => closeCurrent && closeCurrent(), isOpen: () => !!closeCurrent };
}
