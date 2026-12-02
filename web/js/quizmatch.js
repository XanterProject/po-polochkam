// Чистая логика режима опроса: автодополнение тегов и выбор папки по введённому тегу.
import { buildGroupPaths } from "./modal.js";
import { displayName, isRenamed } from "./names.js";

const collator = new Intl.Collator("ru", { numeric: true, sensitivity: "base" });
const norm = (s) => String(s ?? "").trim().toLowerCase();

// Последний сегмент цепочки «A, B, C» (весь ввод, если запятых нет).
export const lastSegment = (input) => String(input ?? "").split(",").pop();

// Теги, имя которых начинается с последнего сегмента ввода (без учёта регистра), по алфавиту, не больше 8.
export function suggest(input, tags) {
  const q = norm(lastSegment(input));
  if (!q) return [];
  return tags
    .filter((t) => norm(t.name).startsWith(q))
    .sort((a, b) => collator.compare(a.name, b.name))
    .slice(0, 8);
}

// -> {tag, groups, mode}. Учитываются только user-группы.
//   single — у тега ровно одна группа; choose — несколько (только они); all — иначе (все группы по полному пути).
export function resolve(input, store) {
  const q = norm(input);
  const tag = q ? store.tags().find((t) => norm(t.name) === q) || null : null;
  const all = store.groups();
  const byId = new Map(all.map((g) => [g.id, g]));
  const sorted = buildGroupPaths(all).map((p) => byId.get(p.id)); // user-группы, ru-порядок полного пути
  const withTag = tag ? sorted.filter((g) => (g.tags || []).includes(tag.id)) : [];
  if (withTag.length === 1) return { tag, groups: withTag, mode: "single" };
  if (withTag.length > 1) return { tag, groups: withTag, mode: "choose" };
  return { tag, groups: sorted, mode: "all" };
}

// Цепочка тегов через запятую: сегменты без пробелов по краям, пустые отброшены.
export function parseChain(input) {
  return String(input ?? "").split(",").map((x) => x.trim()).filter(Boolean);
}

// Подстановка выбранного тега вместо последнего сегмента: «Лицензии, эд» -> «Лицензии, Эдиус».
export function replaceLast(input, name) {
  const s = String(input ?? "");
  const i = s.lastIndexOf(",");
  return i < 0 ? name : s.slice(0, i + 1) + " " + name;
}

// Цепочка сегментов -> {mode, groups, tag, create?}. Теги не наследуются: каждый сегмент ищется
// по тегам своей группы; между уровнями допустимы промежуточные группы. Только user-группы.
//   single/choose — группы с тегом последнего сегмента, у которых предки (по порядку) несут теги предыдущих;
//   create — совпадений нет: create = {parents, missing} — самые глубокие группы, где цепочка обрывается
//            (пусто — верхний уровень), и недостающие сегменты. Один сегмент — как resolve.
export function resolveChain(segments, store) {
  if (segments.length <= 1) return resolve(segments[0] ?? "", store);
  const all = store.groups();
  const byId = new Map(all.map((g) => [g.id, g]));
  const sorted = buildGroupPaths(all).map((p) => byId.get(p.id));
  const tags = segments.map((seg) => store.tags().find((t) => norm(t.name) === norm(seg)) || null);
  const has = (g, k) => !!tags[k] && (g.tags || []).includes(tags[k].id);
  // Совпадает ли префикс цепочки 0..k, оканчивающийся на группе g (жадно вверх по предкам).
  const endsAt = (g, k) => {
    if (!has(g, k)) return false;
    let j = k - 1;
    const seen = new Set([g.id]);
    for (let c = byId.get(g.parent_id); c && j >= 0 && !seen.has(c.id); c = byId.get(c.parent_id)) {
      seen.add(c.id);
      if (c.kind !== "trash" && has(c, j)) j--;
    }
    return j < 0;
  };
  const n = segments.length;
  const tag = tags[n - 1];
  const full = sorted.filter((g) => endsAt(g, n - 1));
  if (full.length === 1) return { tag, groups: full, mode: "single" };
  if (full.length > 1) return { tag, groups: full, mode: "choose" };
  for (let k = n - 2; k >= 0; k--) {
    const parents = sorted.filter((g) => endsAt(g, k));
    if (parents.length) return { tag, groups: [], mode: "create", create: { parents, missing: segments.slice(k + 1) } };
  }
  return { tag, groups: [], mode: "create", create: { parents: [], missing: segments.slice() } };
}

// Обрезка середины строки: fits(s) — помещается ли строка. Сохраняет начало и конец.
export function middleEllipsis(text, fits) {
  if (fits(text)) return text;
  let lo = 0; // сколько символов оставлено (без «…»), lo — помещается
  let hi = text.length;
  const cut = (n) => {
    const head = Math.ceil(n / 2);
    const tail = Math.floor(n / 2);
    return text.slice(0, head) + "…" + (tail ? text.slice(text.length - tail) : "");
  };
  while (lo < hi) {
    const mid = Math.ceil((lo + hi) / 2);
    if (fits(cut(mid))) lo = mid;
    else hi = mid - 1;
  }
  return cut(lo);
}

// Очередь опроса: id элементов по алфавиту отображаемых имён (ru, числа по значению); папки тоже. Вход не меняется.
export function queueIds(items) {
  return items.slice().sort((a, b) => collator.compare(displayName(a), displayName(b))).map((f) => f.id);
}

// Заголовок карточки: у папки впереди «📁», у переименованного в конце «✎».
export const itemTitle = (f) => (f.kind === "dir" ? "📁 " : "") + displayName(f) + (isRenamed(f) ? " ✎" : "");
