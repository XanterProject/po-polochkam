// Строка тегов: чипы в одну строку, «ещё N» разворачивает, «+» создаёт тег; чипы на группах и карточках.
import { openMenu } from "./menu.js";
import * as modal from "./modal.js";
import { showToast } from "./toast.js";

// Чипы тегов в слоте шапки группы / карточки файла: имя и «×» (снять).
export function fillChips(slot, tags) {
  const sig = tags.map((t) => t.id + ":" + t.name).join("|");
  if (slot._sig === sig) return;
  slot._sig = sig;
  slot.textContent = "";
  for (const t of tags) {
    const chip = document.createElement("span");
    chip.className = "tag tag--chip";
    chip.dataset.tag = t.id;
    const name = document.createElement("span");
    name.className = "tag-name";
    name.textContent = t.name;
    const x = document.createElement("span");
    x.className = "tag-x";
    x.textContent = "×";
    x.title = "Снять тег";
    chip.append(name, x);
    slot.appendChild(chip);
  }
}

// Клик по «×» на чипе группы/файла -> tag.detach.
export function attachChipDetach({ canvasEl, conn, overlayRoot }) {
  canvasEl.addEventListener("click", (e) => {
    const x = e.target.closest && e.target.closest(".tag-x");
    if (!x) return;
    const chip = x.closest(".tag");
    const owner = chip.closest(".group, .card-file");
    if (!owner || !owner.dataset.id) return;
    const target = owner.classList.contains("group") ? "group" : "file";
    conn.send("tag.detach", { tag_id: +chip.dataset.tag, target, ids: [+owner.dataset.id] })
      .catch((err) => showToast(err.message, overlayRoot));
  });
}

export function createTagsBar({ el, store, conn, overlayRoot }) {
  const toast = (e) => showToast(e && e.message ? e.message : String(e), overlayRoot);
  el.textContent = "";
  const clip = document.createElement("div");
  clip.className = "tags-clip";
  const row = document.createElement("div");
  row.className = "tags-row";
  clip.appendChild(row);
  const moreBtn = document.createElement("button");
  moreBtn.type = "button";
  moreBtn.className = "tags-more";
  moreBtn.hidden = true;
  const addBtn = document.createElement("button");
  addBtn.type = "button";
  addBtn.className = "tags-add";
  addBtn.textContent = "+";
  addBtn.title = "Добавить тег";
  el.append(clip, moreBtn, addBtn);

  let expanded = false;
  let sig = null;
  let hiddenCount = 0;

  function rebuild() {
    const tags = store.sortedTags();
    const next = tags.map((t) => t.id + ":" + t.name + ":" + (store.tagUsage(t.id) === 0)).join("|");
    if (next === sig) return false;
    sig = next;
    row.textContent = "";
    for (const t of tags) {
      const c = document.createElement("span");
      c.className = "tag" + (store.tagUsage(t.id) === 0 ? " tag--unused" : "");
      c.dataset.tag = t.id;
      c.textContent = t.name;
      c.title = store.tagUsage(t.id) === 0 ? t.name + " — не назначен ни одной папке" : t.name;
      row.appendChild(c);
    }
    return true;
  }

  // Чипы, ушедшие на вторую и следующие строки, считаются скрытыми.
  function measure() {
    const chips = row.children;
    if (!chips.length) {
      hiddenCount = 0;
      clip.style.height = "";
      moreBtn.hidden = true;
      return;
    }
    const top = chips[0].offsetTop;
    const lineH = chips[0].offsetHeight;
    let n = 0;
    for (const c of chips) if (c.offsetTop > top + 2) n++;
    hiddenCount = n;
    if (n === 0) expanded = false;
    moreBtn.hidden = n === 0;
    moreBtn.textContent = expanded ? "▴ свернуть" : `▾ ещё ${n}`;
    moreBtn.setAttribute("aria-expanded", String(expanded));
    clip.style.height = (expanded ? row.scrollHeight : lineH) + "px";
  }

  function update() {
    rebuild();
    measure();
  }

  moreBtn.addEventListener("click", () => {
    expanded = !expanded;
    measure();
  });

  addBtn.addEventListener("click", async () => {
    const name = await modal.prompt("Новый тег", "");
    if (name === null) return;
    conn.send("tag.create", { name }).catch(toast);
  });

  async function rename(t) {
    const name = await modal.prompt("Новое название тега:", t.name);
    if (name === null || name.trim() === t.name) return;
    conn.send("tag.update", { id: t.id, name }).catch(toast);
  }
  async function remove(t) {
    const ok = await modal.confirm(`Удалить тег „${t.name}“? Он будет снят со всех папок и файлов.`,
      { danger: true, okLabel: "Удалить" });
    if (ok) conn.send("tag.delete", { id: t.id }).catch(toast);
  }
  row.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    const chip = e.target.closest && e.target.closest(".tag");
    const t = chip && store.tag(+chip.dataset.tag);
    if (!t) return;
    openMenu({ x: e.clientX, y: e.clientY }, [
      { hotkey: 1, label: "Изменить", id: "edit", action: () => rename(t) },
      { hotkey: 2, label: "Удалить", id: "delete", action: () => remove(t) },
    ]);
  });

  store.subscribe(update);
  if (typeof ResizeObserver !== "undefined") new ResizeObserver(measure).observe(clip);
  update();
  return { update, hiddenCount: () => hiddenCount, isExpanded: () => expanded };
}
