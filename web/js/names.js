// Отображаемые имена элементов: новое имя (переименование до «Применить») или исходное.

export const displayName = (f) => f.new_name ?? f.name;

export const isRenamed = (f) => f.new_name !== null && f.new_name !== undefined;

// Расширение для значка: у переименованного — из нового имени (a.txt → a.pdf показывает PDF;
// без точки или «.gitignore» — нет), иначе — сохранённое сканером; у папки — нет.
export function displayExt(f) {
  if (f.kind === "dir") return "";
  if (!isRenamed(f)) return f.ext || "";
  const s = String(f.new_name);
  const dot = s.lastIndexOf(".");
  return dot <= 0 ? "" : s.slice(dot + 1).toLowerCase();
}

// Что выделить в поле переименования: имя без последнего расширения; у папки, у имени без точки
// и у «.gitignore» (точка только в начале) — всё имя.
export function stemRange(name, isDir = false) {
  const s = String(name ?? "");
  const dot = s.lastIndexOf(".");
  return [0, isDir || dot <= 0 ? s.length : dot];
}
