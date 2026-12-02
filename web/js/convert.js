// «Преобразовать в группу»: папка на поле становится группой со своими файлами (необратимо).
import { showToast } from "./toast.js";
import { newGroupColor } from "./prefs.js";

// Нераскрытую папку сначала читаем (tree.expand: ack приходит после записи в базу),
// затем item.convert. Ошибки — тостом; ничего не бросает.
export async function convertFolder({ store, conn, id, color = newGroupColor(), toast = (t) => showToast(t) }) {
  const msg = (e) => (e && e.message ? e.message : String(e));
  const f = store.file(id);
  if (!f) return;
  try {
    if (!f.loaded) await conn.send("tree.expand", { file_id: id });
    await conn.send("item.convert", { item_id: id, color });
  } catch (e) {
    toast(msg(e));
  }
}
