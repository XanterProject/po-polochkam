import { test, assertEq } from "./harness.js";
import { blockNativeDrag } from "../nativedrag.js";

// DragEvent с DataTransfer заданных типов (в DataTransfer() из конструктора можно положить только строки)
function dragEvent(type, types) {
  const dt = new DataTransfer();
  for (const t of types) dt.setData(t, t === "text/uri-list" ? "file:///C:/x.txt" : "C:\\x.txt");
  return new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt });
}

function setup() {
  const host = document.createElement("div");
  host.innerHTML = '<span class="path">C:\\папка\\файл.txt</span><input class="field">';
  document.body.appendChild(host);
  let hints = 0;
  const off = blockNativeDrag({ doc: host, onExternal: () => hints++ });
  return { host, off, hints: () => hints, span: host.querySelector(".path"), field: host.querySelector(".field") };
}

test("nativedrag: нативный dragstart отменён везде, кроме полей ввода", () => {
  const s = setup();
  try {
    const a = dragEvent("dragstart", []);
    s.span.dispatchEvent(a);
    assertEq(a.defaultPrevented, true, "текст пути не уезжает в DataTransfer");
    const b = dragEvent("dragstart", []);
    s.field.dispatchEvent(b);
    assertEq(b.defaultPrevented, false, "поле ввода");
  } finally { s.off(); s.host.remove(); }
});

test("nativedrag: ссылка/путь из-за страницы не принимается (нет перехода на file:///), подсказка один раз", () => {
  const s = setup();
  try {
    for (const type of ["dragenter", "dragover", "drop"]) {
      const e = dragEvent(type, ["text/uri-list", "text/plain"]);
      s.span.dispatchEvent(e);
      assertEq(e.defaultPrevented, true, type);
      if (type !== "drop") assertEq(e.dataTransfer.dropEffect, "none", type + " dropEffect");
    }
    // и в поле ввода тоже — ссылку на файл туда не бросить
    const f = dragEvent("dragover", ["text/uri-list"]);
    s.field.dispatchEvent(f);
    assertEq(f.defaultPrevented, true, "поле + uri-list");
    s.span.dispatchEvent(dragEvent("dragenter", ["text/uri-list"]));
    assertEq(s.hints(), 1, "подсказка не повторяется подряд");
  } finally { s.off(); s.host.remove(); }
});

test("nativedrag: обычный текст можно бросить в поле ввода", () => {
  const s = setup();
  try {
    const e = dragEvent("dragover", ["text/plain"]);
    s.field.dispatchEvent(e);
    assertEq(e.defaultPrevented, false);
    assertEq(s.hints(), 0);
  } finally { s.off(); s.host.remove(); }
});
