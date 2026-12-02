import { test, assertEq } from "./harness.js";
import { displayName, displayExt, isRenamed, stemRange } from "../names.js";
import { convertFolder } from "../convert.js";

test("displayName: new_name wins, null/undefined falls back to name", () => {
  assertEq(displayName({ name: "a.txt", new_name: "b.txt" }), "b.txt");
  assertEq(displayName({ name: "a.txt", new_name: null }), "a.txt");
  assertEq(displayName({ name: "a.txt" }), "a.txt");
});

test("displayExt: from the display name when renamed, stored ext otherwise, none for folders", () => {
  assertEq(displayExt({ name: "a.txt", ext: "txt", new_name: "a.PDF" }), "pdf");
  assertEq(displayExt({ name: "a.txt", ext: "txt", new_name: "a" }), "");
  assertEq(displayExt({ name: "a.txt", ext: "txt", new_name: ".gitignore" }), "");
  assertEq(displayExt({ name: "a.txt", ext: ".txt", new_name: null }), ".txt");
  assertEq(displayExt({ name: "Папка", kind: "dir", ext: "", new_name: "П.v2" }), "");
});

test("isRenamed: only a non-null new_name", () => {
  assertEq(isRenamed({ name: "a", new_name: "b" }), true);
  assertEq(isRenamed({ name: "a", new_name: null }), false);
  assertEq(isRenamed({ name: "a" }), false);
});

test("stemRange: name without the last extension; dotfiles, no ext and folders — whole name", () => {
  // в брифе указано [0,5], но это выделило бы «a.b.t»; по спецификации — имя без расширения, «a.b»
  assertEq(stemRange("a.b.txt"), [0, 3]);
  assertEq(stemRange(".gitignore"), [0, 10]);
  assertEq(stemRange("README"), [0, 6]);
  assertEq(stemRange("отчёт.docx"), [0, 5]);
  assertEq(stemRange("Папка.v2", true), [0, 8]);
});

function fakeConn(store, { fail = {} } = {}) {
  const calls = [];
  return {
    calls,
    send(type, payload) {
      calls.push([type, payload]);
      if (fail[type]) return Promise.reject(new Error(fail[type]));
      if (type === "tree.expand") store.files.set(payload.file_id, { ...store.file(payload.file_id), loaded: true });
      return Promise.resolve({});
    },
  };
}
const fakeStore = (files) => {
  const files_ = new Map(files.map((f) => [f.id, f]));
  return { files: files_, file: (id) => files_.get(id) };
};

test("convertFolder: loaded folder — only item.convert with color", async () => {
  const store = fakeStore([{ id: 5, kind: "dir", name: "П", loaded: true }]);
  const conn = fakeConn(store);
  await convertFolder({ store, conn, id: 5, color: "#4c8dff", toast: () => {} });
  assertEq(conn.calls, [["item.convert", { item_id: 5, color: "#4c8dff" }]]);
});

test("convertFolder: unread folder — tree.expand first, then item.convert (color null)", async () => {
  const store = fakeStore([{ id: 6, kind: "dir", name: "П", loaded: false }]);
  const conn = fakeConn(store);
  await convertFolder({ store, conn, id: 6, color: null, toast: () => {} });
  assertEq(conn.calls, [["tree.expand", { file_id: 6 }], ["item.convert", { item_id: 6, color: null }]]);
});

test("convertFolder: errors go to toast, expand failure stops before convert", async () => {
  const store = fakeStore([{ id: 7, kind: "dir", name: "П", loaded: false }]);
  const toasts = [];
  let conn = fakeConn(store, { fail: { "tree.expand": "Нет доступа" } });
  await convertFolder({ store, conn, id: 7, color: null, toast: (t) => toasts.push(t) });
  assertEq(conn.calls.map((c) => c[0]), ["tree.expand"]);
  conn = fakeConn(store, { fail: { "item.convert": "Преобразовать можно только папку на поле" } });
  store.files.set(7, { ...store.file(7), loaded: true });
  await convertFolder({ store, conn, id: 7, color: null, toast: (t) => toasts.push(t) });
  assertEq(toasts, ["Нет доступа", "Преобразовать можно только папку на поле"]);
});
