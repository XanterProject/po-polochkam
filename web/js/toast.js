// Маленькое уведомление в #overlay-root.
export function showToast(text, root = document.getElementById("overlay-root"), ms = 4000, kind = "error") {
  const t = document.createElement("div");
  t.className = kind === "info" ? "toast info" : "toast";
  t.setAttribute("role", "alert");
  t.textContent = text;
  root.appendChild(t);
  setTimeout(() => t.remove(), ms);
  return t;
}
