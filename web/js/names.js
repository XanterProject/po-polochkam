// Отображаемые имена элементов: новое имя (переименование до «Применить») или исходное.

export const displayName = (f) => f.new_name ?? f.name;

export const isRenamed = (f) => f.new_name !== null && f.new_name !== undefined;

// Что выделить в поле переименования: имя без последнего расширения; у папки, у имени без точки
// и у «.gitignore» (точка только в начале) — всё имя.
export function stemRange(name, isDir = false) {
  const s = String(name ?? "");
  const dot = s.lastIndexOf(".");
  return [0, isDir || dot <= 0 ? s.length : dot];
}
