// Чистая логика режима опроса: автодополнение тегов и выбор папки по введённому тегу.
import { buildGroupPaths } from "./modal.js";
import { displayName, isRenamed } from "./names.js";

const collator = new Intl.Collator("ru", { numeric: true, sensitivity: "base" });
const norm = (s) => String(s ?? "").trim().toLowerCase();

// Теги, имя которых начинается с ввода (без учёта регистра), по алфавиту, не больше 8.
export function suggest(input, tags) {
  const q = norm(input);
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
