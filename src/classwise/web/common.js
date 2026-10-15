// Shared by the signed-in pages: escaping, API calls, and the header.
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function api(path, opts = {}) {
  const res = await fetch(path, { ...opts, headers: { "Content-Type": "application/json" } });
  if (res.status === 401) {
    location.href = "/?next=" + encodeURIComponent(location.pathname + location.search);
    throw new Error("Signed out");
  }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Something went wrong (" + res.status + ")");
  return body;
}

async function setupHeader() {
  const header = $("header");
  addEventListener("scroll", () => header.classList.toggle("scrolled", scrollY > 4), { passive: true });
  const user = await api("/api/auth/me");
  $("#who").textContent = user.name;
  $("#signout").onclick = async () => { await api("/api/auth/logout", { method: "POST" }); location.href = "/"; };
  return user;
}
