import { test, assertEq } from "./harness.js";
import { formatSize, formatDate, attrsText, typeText, dirsizeText, createProps } from "../props.js";

const nb = (s) => s.replace(/\s/g, " ");
const tick = (ms = 10) => new Promise((r) => setTimeout(r, ms));
async function until(fn, what) {
  for (let i = 0; i < 200; i++) {
    if (fn()) return;
    await tick();
  }
  throw new Error("не дождались: " + what);
}

test("formatSize: русские единицы с одним знаком", () => {
  assertEq([0, 1, 1023].map((n) => nb(formatSize(n))), ["0 Б", "1 Б", "1 023 Б"]);
  assertEq([1024, 1536, 10 * 1024].map((n) => nb(formatSize(n))), ["1,0 КБ", "1,5 КБ", "10,0 КБ"]);
  assertEq(nb(formatSize(5 * 1024 * 1024)), "5,0 МБ");
  assertEq(nb(formatSize(1.5 * 1024 ** 3)), "1,5 ГБ");
  assertEq(nb(formatSize(2.25 * 1024 ** 4)), "2,3 ТБ");
  assertEq(nb(formatSize(3000 * 1024 ** 4)), "3 000,0 ТБ"); // выше ТБ единиц нет
});

test("formatSize: округление не даёт «1024,0 КБ»; мусор -> тире", () => {
  assertEq(nb(formatSize(1024 * 1024 - 1)), "1,0 МБ");
  assertEq([null, undefined, "x", -1].map(formatSize), ["—", "—", "—", "—"]);
});

test("formatDate: дд.мм.гггг чч:мм", () => {
  assertEq(formatDate("2026-11-30T14:05:09"), "30.11.2026 14:05");
  assertEq(formatDate("2026-01-02 03:04:00"), "02.01.2026 03:04");
  assertEq([formatDate(""), formatDate(null), formatDate("вчера")], ["—", "—", "—"]);
});

test("attrsText: перевод и порядок", () => {
  assertEq(attrsText(["readonly", "hidden", "system", "archive"]), "только чтение, скрытый, системный, архивный");
  assertEq(attrsText([]), "—");
  assertEq(attrsText(["weird"]), "weird");
});

test("typeText и dirsizeText", () => {
  assertEq(typeText({ kind: "dir", ext: "" }), "Папка");
  assertEq(typeText({ kind: "file", ext: ".pdf" }), ".pdf");
  assertEq(typeText({ kind: "file", ext: "" }), "Файл");
  assertEq(nb(dirsizeText({ files: 21, dirs: 2, size: 1.5 * 1024 ** 3 })), "21 файл, 2 папки, 1,5 ГБ");
  assertEq(nb(dirsizeText({ files: 1500, dirs: 5, size: 0 })), "1 500 файлов, 5 папок, 0 Б");
});

// ---------- окно на поддельном соединении ----------
function mk(file, answers) {
  const log = [];
  const root = document.createElement("div");
  document.body.appendChild(root);
  const conn = {
    send: (type, payload = {}) => {
      log.push([type, payload]);
      if (answers[type]) return answers[type](payload);
      return Promise.resolve({ type: "ack" });
    },
  };
  const store = { file: (id) => (id === file.id ? file : null) };
  const props = createProps({ store, conn, overlayRoot: root });
  return { props, log, root, done: () => root.remove() };
}
const top = () => [...document.querySelectorAll(".modal-backdrop.open")].pop();
const q = (sel) => (top() ? top().querySelector(sel) : null);
const FILE_STAT = { type: "stat", name: "a.pdf", path: "D:\\src\\a.pdf", kind: "file", ext: ".pdf", size: 1536,
  ctime: "2026-01-02T03:04:05", mtime: "2026-11-30T14:05:09", atime: "2026-11-30T15:00:00", attrs: ["readonly", "archive"] };
const DIR_STAT = { ...FILE_STAT, name: "Драйверы", path: "D:\\src\\Драйверы", kind: "dir", ext: "", size: null, attrs: [] };

async function closeTop() {
  q(".props-close").click();
  await until(() => !document.querySelector(".modal.props"), "окно закрыто");
}

test("props: файл — поля, переводы, кнопки уходят с file_id", async () => {
  const t = mk({ id: 7 }, { "shell.stat": () => Promise.resolve(FILE_STAT) });
  const p = t.props.open(7);
  await until(() => q(".modal.props"), "окно");
  assertEq(q(".props-name").textContent, "a.pdf");
  assertEq(q(".props-path").textContent, "D:\\src\\a.pdf");
  assertEq(q(".props-type").textContent, ".pdf");
  assertEq(nb(q(".props-size").textContent), "1,5 КБ");
  assertEq(q(".props-ctime").textContent, "02.01.2026 03:04");
  assertEq(q(".props-mtime").textContent, "30.11.2026 14:05");
  assertEq(q(".props-attrs").textContent, "только чтение, архивный");
  assertEq(!!q(".props-dirsize"), false); // у файла размер известен сразу
  q(".props-open").click();
  q(".props-reveal").click();
  q(".props-win").click();
  assertEq(t.log.map((l) => l[0]), ["shell.stat", "shell.open", "shell.reveal", "shell.properties"]);
  assertEq(t.log.slice(1).every((l) => l[1].file_id === 7), true);
  await closeTop();
  await p;
  t.done();
});

test("props: shell.stat вернул ошибку — тост, окна нет", async () => {
  const t = mk({ id: 7 }, { "shell.stat": () => Promise.reject(new Error("Файл не найден")) });
  assertEq(await t.props.open(7), false);
  assertEq(t.root.querySelector(".toast").textContent, "Файл не найден");
  assertEq(!!document.querySelector(".modal.props"), false);
  t.done();
});

test("props: папка — «Посчитать размер» показывает спиннер, затем итог", async () => {
  let resolveSize;
  const t = mk({ id: 3 }, {
    "shell.stat": () => Promise.resolve(DIR_STAT),
    "shell.dirsize": () => new Promise((r) => (resolveSize = r)),
  });
  const p = t.props.open(3);
  await until(() => q(".modal.props"), "окно");
  assertEq(q(".props-type").textContent, "Папка");
  assertEq(q(".props-size").textContent, "—");
  q(".props-dirsize").click();
  assertEq(q(".props-spinner").hidden, false);
  assertEq(q(".props-dirsize").disabled, true);
  resolveSize({ type: "dirsize", size: 3 * 1024 ** 2, files: 2, dirs: 1 });
  await until(() => q(".props-spinner").hidden, "спиннер убран");
  assertEq(nb(q(".props-size").textContent), "2 файла, 1 папка, 3,0 МБ");
  assertEq(t.log.map((l) => l[0]), ["shell.stat", "shell.dirsize"]);
  await closeTop();
  await p;
  assertEq(t.log.some((l) => l[0] === "shell.dirsize.cancel"), false); // считать уже нечего — отмена не нужна
  t.done();
});

test("props: закрытие окна во время подсчёта отменяет его на сервере; поздний ответ ничего не ломает", async () => {
  let resolveSize;
  const t = mk({ id: 3 }, {
    "shell.stat": () => Promise.resolve(DIR_STAT),
    "shell.dirsize": () => new Promise((r) => (resolveSize = r)),
  });
  const p = t.props.open(3);
  await until(() => q(".modal.props"), "окно");
  q(".props-dirsize").click();
  await closeTop();
  await p;
  assertEq(t.log.map((l) => l[0]), ["shell.stat", "shell.dirsize", "shell.dirsize.cancel"]);
  resolveSize({ type: "dirsize", size: 1, files: 1, dirs: 0 });
  await tick(20);
  assertEq(t.root.querySelectorAll(".toast").length, 0);
  t.done();
});

test("props: ошибка подсчёта — тост и кнопка снова доступна", async () => {
  const t = mk({ id: 3 }, {
    "shell.stat": () => Promise.resolve(DIR_STAT),
    "shell.dirsize": () => Promise.reject(new Error("Нет доступа")),
  });
  const p = t.props.open(3);
  await until(() => q(".modal.props"), "окно");
  q(".props-dirsize").click();
  await until(() => t.root.querySelector(".toast"), "тост");
  assertEq(t.root.querySelector(".toast").textContent, "Нет доступа");
  assertEq(q(".props-dirsize").disabled, false);
  assertEq(q(".props-spinner").hidden, true);
  await closeTop();
  await p;
  t.done();
});

test("props: неизвестный файл — ничего не открывается", async () => {
  const t = mk({ id: 1 }, {});
  assertEq(await t.props.open(99), false);
  assertEq(t.log, []);
  t.done();
});
