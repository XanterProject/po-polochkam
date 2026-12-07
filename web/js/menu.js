// Контекстные меню: openMenu (цифры 1–9, Esc, стрелки), menuFor (чистая), attachContextMenus (обвязка).
import * as modal from "./modal.js";
import { showToast } from "./toast.js";
import { displayName, stemRange } from "./names.js";
import { convertFolder } from "./convert.js";
import { newGroupColor } from "./prefs.js";

const rootEl = () => document.getElementById("overlay-root") || document.body;

// ---------- чистая часть ----------
// ctx: {where — "tree" | "canvas", count — размер выделения, treeVisible — папка видна в дереве (для пункта на поле),
//       canConvert — папка на поле (user-группа или пустота), одна; act(name, entity) — вызывается действием пункта}
// «Удалить» — всегда последний: черта сверху (separatorBefore), красная рамка (danger).
export function menuFor(kind, entity, store, ctx = {}) {
  const act = (name) => () => ctx.act && ctx.act(name, entity);
  const item = (hotkey, label, name, disabled = false) => ({ hotkey, label, id: name, action: act(name), disabled });
  const where = ctx.where || "canvas";
  const multi = (ctx.count || 1) > 1;
  const numbered = (rows) => rows.map(([label, name, off, extra], i) => ({
    hotkey: i + 1, label, id: name, action: act(name), disabled: !!off, ...extra }));
  const del = (label) => [label, "trash", false, { danger: true, separatorBefore: true }];
  if (kind === "dir") {
    const rows = [];
    if (where === "canvas" && ctx.treeVisible) rows.push(["Показать в дереве", "showInTree", multi]);
    rows.push(
      ["Открыть путь", "reveal", multi],
      ["Свойства", "properties", multi],
      ["Переименовать", "renameItem", multi],
    );
    if (where === "canvas") {
      if (ctx.canConvert && !multi) rows.push(["Преобразовать в группу", "convert", false]);
      rows.push(["Сбросить в нераспределённое", "unassign", false]);
    }
    rows.push(["Копировать путь", "copyPath", false], del("Удалить"));
    return numbered(rows);
  }
  if (kind === "file") {
    const rows = [
      ["Открыть файл", "openFile", multi],
      ["Открыть путь", "reveal", multi],
      ["Свойства", "properties", multi],
      ["Переименовать", "renameItem", multi],
    ];
    if (where === "canvas") rows.push(["Сбросить в нераспределённое", "unassign", false]);
    rows.push(["Копировать путь", "copyPath", false], del("Удалить"));
    return numbered(rows);
  }
  if (kind === "group") {
    const locked = entity.kind === "trash";
    return [
      item(1, "Новая подгруппа", "newSubgroup", locked),
      item(2, "Переименовать", "rename", locked),
      item(3, "Цвет", "color", locked),
      item(4, "Создать ярлык", "makeLink", locked),
      item(5, "Расформировать…", "disband", locked),
      item(6, store.isCollapsed(entity.id) ? "Развернуть" : "Свернуть", "toggleCollapse"),
    ];
  }
  if (kind === "link") {
    return [
      item(1, "Перейти к оригиналу", "gotoTarget"),
      { ...item(2, "Удалить ярлык", "deleteLink"), danger: true, separatorBefore: true },
    ];
  }
  return [];
}

// ---------- само меню ----------
let current = null;

export function closeMenu() {
  if (current) current.close();
}

export function openMenu(screenPt, items) {
  closeMenu();
  const menu = document.createElement("div");
  menu.className = "ctx-menu";
  menu.setAttribute("role", "menu");
  menu.addEventListener("contextmenu", (e) => e.preventDefault());
  const nodes = items.map((it) => {
    const b = document.createElement("button");
    b.type = "button";
    if (it.separatorBefore) {
      const sep = document.createElement("div");
      sep.className = "ctx-sep";
      sep.setAttribute("role", "separator");
      menu.appendChild(sep);
    }
    b.className = "ctx-item" + (it.disabled ? " disabled" : "") + (it.danger ? " danger" : "");
    b.setAttribute("role", "menuitem");
    if (it.disabled) b.setAttribute("aria-disabled", "true");
    b.tabIndex = -1;
    const label = document.createElement("span");
    label.className = "label";
    label.textContent = it.label;
    const hk = document.createElement("span");
    hk.className = "hk";
    hk.textContent = String(it.hotkey);
    b.append(label, hk);
    b.addEventListener("click", (e) => {
      e.stopPropagation();
      run(it);
    });
    menu.appendChild(b);
    return b;
  });
  let focused = -1;
  const setFocus = (i) => {
    focused = i;
    nodes.forEach((n, j) => n.classList.toggle("focus", j === i));
  };
  const step = (dir) => {
    const n = items.length;
    for (let k = 1; k <= n; k++) {
      const i = (((focused < 0 ? (dir > 0 ? -1 : 0) : focused) + dir * k) % n + n) % n;
      if (!items[i].disabled) return setFocus(i);
    }
  };
  function run(it) {
    if (it.disabled) return;
    close();
    it.action();
  }
  const onKey = (e) => {
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      close();
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      e.stopPropagation();
      step(e.key === "ArrowDown" ? 1 : -1);
    } else if (e.key === "Enter") {
      e.preventDefault();
      e.stopPropagation();
      if (focused >= 0) run(items[focused]);
    } else if (/^[1-9]$/.test(e.key) && !e.ctrlKey && !e.altKey && !e.metaKey) {
      e.preventDefault();
      e.stopPropagation();
      const it = items.find((x) => x.hotkey === +e.key);
      if (it) run(it);
    }
  };
  const onDown = (e) => {
    if (!menu.contains(e.target)) close();
  };
  const onGone = () => close();
  function close() {
    if (current !== handle) return;
    current = null;
    document.removeEventListener("keydown", onKey, true);
    document.removeEventListener("pointerdown", onDown, true);
    window.removeEventListener("blur", onGone);
    window.removeEventListener("resize", onGone);
    menu.remove();
  }
  const handle = { close };
  current = handle;
  document.addEventListener("keydown", onKey, true);
  document.addEventListener("pointerdown", onDown, true);
  window.addEventListener("blur", onGone);
  window.addEventListener("resize", onGone);

  rootEl().appendChild(menu);
  // внутри окна: после вставки известен размер
  // offset*, а не getBoundingClientRect: до появления меню оно сжато scale(.96)
  const M = 8;
  const x = Math.max(M, Math.min(screenPt.x, innerWidth - menu.offsetWidth - M));
  const y = Math.max(M, Math.min(screenPt.y, innerHeight - menu.offsetHeight - M));
  menu.style.left = x + "px";
  menu.style.top = y + "px";
  requestAnimationFrame(() => menu.classList.add("open"));
  return close;
}

// ---------- обвязка: события, действия ----------
export function attachContextMenus({ store, conn, selection, canvas, canvasEl, listEl, dnd, overlayRoot, props, sidebar }) {
  const toast = (text, kind) => showToast(text, overlayRoot, undefined, kind);
  const fail = (e) => toast(e && e.message ? e.message : String(e));
  const send = (type, payload) => conn.send(type, payload).catch(fail);

  async function copy(text) {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      // запасной путь, если буфер обмена запрещён политикой страницы
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.cssText = "position:fixed;left:-9999px;top:0";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand && document.execCommand("copy");
      ta.remove();
      if (!ok) return toast("Не удалось скопировать");
    }
    toast("Скопировано", "info");
  }

  const trashGroup = () => store.groups().find((g) => g.kind === "trash");

  // Ярлык появляется в store по патчу сервера; подсвечиваем его, как только он там окажется.
  function revealNewLink(known, targetId, containerId) {
    let stop = null;
    const find = () => store.links().find(
      (l) => !known.has(l.id) && l.target_group_id === targetId && l.container_group_id === containerId);
    const tryReveal = () => {
      const l = find();
      if (!l) return false;
      if (stop) stop();
      canvas.revealLink(l.id);
      return true;
    };
    if (tryReveal()) return;
    stop = store.subscribe(tryReveal);
    setTimeout(() => stop && stop(), 5000);
  }

  const actions = {
    openFile: (f) => send("shell.open", { file_id: f.id }),
    reveal: (f) => send("shell.reveal", { file_id: f.id }),
    properties: (f) => props && props.open(f.id),
    showInTree: (f) => sidebar && sidebar.reveal(f.id),
    unassign: (_f, ids) => dnd.assignFiles(ids, null),
    trash: (_f, ids) => {
      const t = trashGroup();
      if (t) dnd.assignFiles(ids, t.id, "files.trash");
      else send("files.trash", { file_ids: ids });
    },
    // Новое имя хранится в базе и применяется при «Применить»; у файла предвыделено имя без расширения.
    async renameItem(f) {
      const cur = displayName(f);
      let applied = false;
      // сервер отклонил имя — ошибка под полем, окно остаётся; принял — окно закрывается
      const validate = async (v) => {
        const n = v.trim();
        if (!n || n === cur) return null;
        try {
          await conn.send("item.rename", { item_id: f.id, name: n });
          applied = true;
          return null;
        } catch (e) {
          return e && e.message ? e.message : String(e);
        }
      };
      await modal.prompt("Новое имя:", cur, { select: stemRange(cur, f.kind === "dir"), validate });
      return applied;
    },
    // Необратимо: папка становится группой со своими файлами и в дерево не возвращается.
    convert: (f) => convertFolder({ store, conn, id: f.id, color: newGroupColor(), toast: (t) => toast(t) }),
    copyPath: (_f, ids) => copy(ids.map((id) => (store.file(id) || {}).path).filter(Boolean).join("\n")),
    async newSubgroup(g) {
      const name = await modal.prompt("Название подгруппы:", "");
      if (name === null || !name.trim()) return;
      send("group.create", { parent_id: g.id, name: name.trim(), x: 0, y: 0, color: newGroupColor() });
    },
    async rename(g) {
      const name = await modal.prompt("Новое название группы:", g.name);
      if (name === null || !name.trim() || name.trim() === g.name) return;
      send("group.update", { id: g.id, name: name.trim() });
    },
    async color(g) {
      const c = await modal.pickColor(g.color ?? null);
      if (c === undefined || c === (g.color ?? null)) return;
      send("group.update", { id: g.id, color: c });
    },
    async makeLink(g) {
      const items = modal.buildGroupPaths(store.groups(), g.id);
      if (!items.length) return toast("Нет группы, куда можно положить ярлык");
      const container = await modal.pickGroup(`Куда положить ярлык „${g.name}“?`, items);
      if (container === undefined) return;
      const known = new Set(store.links().map((l) => l.id));
      conn.send("link.create", { target_group_id: g.id, container_group_id: container })
        .then(() => revealNewLink(known, g.id, container), fail);
    },
    async disband(g) {
      // пустую группу расформировываем сразу: терять нечего
      const empty = !store.groupFileCount(g.id) && !store.childGroups(g.id).length && !store.groupLinks(g.id).length
        && !store.links().some((l) => l.target_group_id === g.id); // ярлыки на неё тоже исчезнут
      if (empty) return send("group.disband", { id: g.id });
      const where = g.parent_id != null ? "в родительскую группу" : "в нераспределённые";
      const ok = await modal.confirm(`Расформировать группу „${g.name}“? Файлы перейдут ${where}`, { danger: true, okLabel: "Расформировать" });
      if (ok) send("group.disband", { id: g.id });
    },
    toggleCollapse: (g) => canvas.toggleCollapse(g.id),
    gotoTarget: (l) => canvas.focusGroup(l.target_group_id),
    deleteLink: (l) => send("link.delete", { id: l.id }),
  };

  // Папка лежит на поле сама: в пользовательской группе или в пустоте.
  function onField(f) {
    if ((f.group_id ?? null) !== null) {
      const g = store.group(f.group_id);
      return !!g && g.kind === "user";
    }
    return f.x != null && f.y != null;
  }

  function show(e, kind, entity, ids, where) {
    const count = ids ? ids.length : 1;
    const items = menuFor(kind, entity, store, {
      count,
      where,
      treeVisible: kind === "dir" && where === "canvas" && !store.isPlaced(entity.id),
      canConvert: kind === "dir" && where === "canvas" && count === 1 && onField(entity),
      act: (name, ent) => actions[name](ent, ids),
    });
    openMenu({ x: e.clientX, y: e.clientY }, items);
  }

  function fileMenu(e, id, where) {
    const f = store.file(id);
    if (!f) return;
    if (!selection.has(id)) {
      selection.set([id]);
      selection.setAnchor(id);
    }
    show(e, f.kind === "dir" ? "dir" : "file", f, selection.ids().filter((i) => store.file(i)), where);
  }

  canvasEl.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    const t = e.target.closest ? e.target.closest(".card, .group") : null;
    if (t && t.classList.contains("card-file")) return fileMenu(e, +t.dataset.id, "canvas");
    if (t && t.classList.contains("card-link")) {
      const l = store.links().find((x) => x.id === +t.dataset.id);
      return l && show(e, "link", l);
    }
    let gid = t && t.classList.contains("group") ? +t.dataset.id : null;
    if (gid === null) {
      const r = canvasEl.getBoundingClientRect();
      gid = canvas.groupAt({ x: e.clientX - r.left, y: e.clientY - r.top });
    }
    const g = gid !== null ? store.group(gid) : null;
    if (g) show(e, "group", g);
  });

  listEl.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    const row = e.target.closest && e.target.closest(".vl-row");
    if (row && row.dataset.id) fileMenu(e, +row.dataset.id, "tree");
  });

  return { actions };
}
