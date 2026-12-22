// Customer support chat: one conversation per browser tab and shipment, kept in sessionStorage.
(() => {
  const box = document.getElementById("chat");
  if (!box) return;
  const thread = document.getElementById("chat-thread");
  const form = document.getElementById("chat-form");
  const text = document.getElementById("chat-text");
  const who = document.getElementById("chat-who");
  const humanBtn = document.getElementById("chat-human");
  const fab = document.querySelector(".chat-fab");
  let token = sessionStorage.getItem("wasel-chat");
  const chatFor = sessionStorage.getItem("wasel-chat-for") || "";
  let lastId = 0, status = "ai", timer = null, busy = false, opener = null;
  const names = { customer: "", ai: "المساعد", staff: "موظف خدمة العملاء", system: "" };

  function add(m) {
    if (m.id && m.id <= lastId) return;
    if (m.id) lastId = m.id;
    const li = document.createElement("li");
    li.className = "m m-" + m.role;
    if (names[m.role]) { const s = document.createElement("span"); s.className = "who"; s.textContent = names[m.role]; li.append(s); }
    const p = document.createElement("p"); p.textContent = m.text; li.append(p);
    thread.append(li);
    thread.scrollTop = thread.scrollHeight;
  }
  function setStatus(s) {
    status = s;
    who.textContent = s === "waiting" ? "بانتظار موظف" : s === "human" ? "موظف خدمة العملاء" : "المساعد الذكي";
    humanBtn.hidden = s !== "ai";
    clearInterval(timer);
    if (s === "waiting" || s === "human") timer = setInterval(poll, 4000);
  }
  function typing(on) {
    let t = thread.querySelector(".typing");
    if (on && !t) { t = document.createElement("li"); t.className = "m m-ai typing"; t.innerHTML = "<p><i></i><i></i><i></i></p>"; t.setAttribute("aria-label", "المساعد يكتب"); thread.append(t); thread.scrollTop = thread.scrollHeight; }
    if (!on && t) t.remove();
  }
  async function api(url, body) {
    const r = await fetch(url, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!r.ok) throw new Error(r.status);
    return r.json();
  }
  async function ensure(tracking) {
    tracking = tracking || "";
    // A chat that began about another shipment stays with it: this page starts its own.
    if (token && tracking && tracking !== chatFor) token = null;
    if (token) {
      try { const d = await api(`/api/chat/${token}?after=0`); d.messages.forEach(add); setStatus(d.status); return; }
      catch { token = null; }
    }
    const d = await api("/api/chat", { tracking_number: tracking || "" });
    token = d.token; sessionStorage.setItem("wasel-chat", token); sessionStorage.setItem("wasel-chat-for", tracking);
    d.messages.forEach(add); setStatus(d.status);
  }
  async function poll() {
    if (!token) return;
    try { const d = await api(`/api/chat/${token}?after=${lastId}`); d.messages.forEach(add); if (d.status !== status) setStatus(d.status); } catch {}
  }
  async function open(e) {
    opener = e && e.currentTarget;
    box.hidden = false; fab.hidden = true;
    text.focus();
    if (!lastId) { try { const page = document.querySelector("[data-tracking]");
      await ensure((opener && opener.dataset.tracking) || (page && page.dataset.tracking)); } catch { add({ role: "system", text: "ما قدرنا نفتح المحادثة. تأكد من اتصالك وجرّب مرة ثانية." }); } }
  }
  function close() { box.hidden = true; fab.hidden = false; (opener || fab).focus(); }

  document.querySelectorAll("[data-open-chat]").forEach(b => b.addEventListener("click", open));
  box.querySelector("[data-close-chat]").addEventListener("click", close);
  box.addEventListener("keydown", e => { if (e.key === "Escape") close(); });
  text.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); } });
  form.addEventListener("submit", async e => {
    e.preventDefault();
    const value = text.value.trim();
    if (!value || busy) return;
    busy = true; text.value = "";
    add({ role: "customer", text: value });
    if (status === "ai") typing(true);
    try {
      const d = await api(`/api/chat/${token}/messages`, { text: value });
      typing(false);
      d.messages.filter(m => m.role !== "customer").forEach(add);
      d.messages.forEach(m => { if (m.id > lastId) lastId = m.id; });
      setStatus(d.status);
    } catch (err) {
      typing(false);
      add({ role: "system", text: String(err.message) === "429" ? "أرسلت رسائل كثيرة بسرعة. انتظر دقيقة وجرّب." : "ما وصلت رسالتك. جرّب مرة ثانية." });
    }
    busy = false; text.focus();
  });
  humanBtn.addEventListener("click", async () => {
    try { const d = await api(`/api/chat/${token}/human`, {}); d.messages.forEach(add); setStatus(d.status); } catch {}
  });
})();
