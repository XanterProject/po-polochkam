// Встроенное (нативное) перетаскивание браузера на странице отключено.
//
// Карточки, строки дерева и теги перетаскиваются своими pointer-событиями (dnd.js) — нативный drag приложению
// не нужен. А браузер по умолчанию сам обрабатывает перенос: выделенный текст (пути в шапке, в окне свойств,
// в опросе, в отчёте) уезжает в DataTransfer, а файл или папка из Проводника, брошенные на страницу, превращаются
// в переход на file:///… — Edge блокирует его с ошибкой в консоли «…не имеет права загружать file:///…».
// Поэтому: свой dragstart отменяется (кроме полей ввода), а чужой перенос на страницу не принимается
// (dropEffect = none, переход не происходит) и даёт подсказку.

const EXTERNAL = ["Files", "text/uri-list"];
const HINT_MS = 4000;

function isExternal(dt) {
  return !!dt && [...dt.types].some((t) => EXTERNAL.includes(t));
}

function isField(t) {
  return !!(t && t.closest && t.closest("input, textarea, [contenteditable=''], [contenteditable='true']"));
}

export function blockNativeDrag({ doc = document, onExternal = () => {} } = {}) {
  let hintAt = -Infinity;
  const hint = () => {
    const now = Date.now();
    if (now - hintAt < HINT_MS) return;
    hintAt = now;
    onExternal();
  };
  const onDragStart = (e) => {
    if (!isField(e.target)) e.preventDefault();
  };
  const onOver = (e) => {
    // текст можно бросить в поле ввода (поиск, тег); файлы и ссылки — никуда
    if (isField(e.target) && !isExternal(e.dataTransfer)) return;
    e.preventDefault();
    if (e.dataTransfer) e.dataTransfer.dropEffect = "none";
    if (e.type === "dragenter" && isExternal(e.dataTransfer)) hint();
  };
  const onDrop = (e) => {
    if (isField(e.target) && !isExternal(e.dataTransfer)) return;
    e.preventDefault();
  };
  doc.addEventListener("dragstart", onDragStart);
  doc.addEventListener("dragenter", onOver);
  doc.addEventListener("dragover", onOver);
  doc.addEventListener("drop", onDrop);
  return () => {
    doc.removeEventListener("dragstart", onDragStart);
    doc.removeEventListener("dragenter", onOver);
    doc.removeEventListener("dragover", onOver);
    doc.removeEventListener("drop", onDrop);
  };
}
