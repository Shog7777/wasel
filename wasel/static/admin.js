// Dashboard: the waiting-chats badge, and the live staff chat.
(() => {
  const els = document.querySelectorAll("[data-badge]");
  async function badges() {
    try {
      const r = await fetch("/admin/api/badges"); if (!r.ok) return;
      const d = await r.json();
      els.forEach(b => { const n = d[b.dataset.badge] || 0; b.textContent = n; b.hidden = !n; });
    } catch {}
  }
  badges(); setInterval(badges, 10000);

  const thread = document.getElementById("thread");
  const form = document.getElementById("staff-form");
  if (!thread || !form) return;
  const conv = thread.dataset.conv;
  const text = document.getElementById("staff-text");
  const names = { customer: "العميل", ai: "المساعد", staff: "أنت", system: "" };
  let lastId = Math.max(0, ...[...thread.children].map(li => +li.dataset.id || 0));
  thread.scrollTop = thread.scrollHeight;
  function add(m) {
    if (m.id <= lastId) return;
    lastId = m.id;
    const li = document.createElement("li");
    li.className = "m m-" + m.role; li.dataset.id = m.id;
    const s = document.createElement("span"); s.className = "who"; s.textContent = names[m.role]; li.append(s);
    const p = document.createElement("p"); p.textContent = m.text; li.append(p);
    const t = document.createElement("time"); t.textContent = m.time; li.append(t);
    thread.append(li); thread.scrollTop = thread.scrollHeight;
  }
  setInterval(async () => {
    try { const r = await fetch(`/admin/api/inbox/${conv}?after=${lastId}`); const d = await r.json(); d.messages.forEach(add); } catch {}
  }, 3000);
  text.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); } });
  form.addEventListener("submit", async e => {
    e.preventDefault();
    const value = text.value.trim(); if (!value) return;
    text.value = "";
    const r = await fetch(`/admin/api/inbox/${conv}/messages`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: value }) });
    if (r.ok) add(await r.json()); else { text.value = value; }
    text.focus();
  });
})();
