// AI replies in the staff app, kept apart from app.js so the lanes merge
// cleanly. Loaded after app.js and uses its helpers (api, esc, clock, plural,
// toast, icon, ask, me, who, avatarFor, formatPhone, NONE, TZ, CHANNEL).
// app.js calls in through window.RepliesMore at the points named below.
// Same text rules as app.js: sentence case, no em dash, "nothing" as NONE.
"use strict";

window.RepliesMore = (() => {
  function slot(id, anchor, where = "afterend", cls = "list") {
    let el = document.getElementById(id);
    if (!el && anchor) {
      el = document.createElement("div");
      el.id = id;
      el.className = cls;
      anchor.insertAdjacentElement(where, el);
    }
    return el;
  }

  const MODE = { off: "Off", trial: "Trial", live: "Live" };
  const ACTION = {
    reply: "Answered",
    greet: "Greeted",
    close: "Closed the chat",
    handover: "Handed to staff",
    quiet: "Left quiet",
    skip: "Left for staff",
    superseded: "Held back",
    budget: "Stopped by the monthly limit",
    error: "Did not run",
  };
  const KIND = {
    greeting: "Greeting", question: "Question", closing: "Thanks or goodbye", collaboration: "Collaboration",
    complaint: "Complaint", human: "Asked for a person", spam: "Not about the shop", media: "Picture or voice note",
  };
  const LANG = { english: "English", roman_urdu: "Roman Urdu", urdu: "Urdu" };
  const usd = (n) => `$${Number(n || 0).toFixed(n && n < 1 ? 3 : 2)}`;

  function runLine(r, canRate) {
    const trial = r.mode === "trial";
    const said = r.reply_text
      ? `<div class="words" style="white-space:pre-wrap;border-left:3px solid var(--color-n200);padding-left:10px;margin:6px 0">${esc(r.reply_text)}</div>`
      : "";
    const verb = trial && r.reply_text ? "Would have sent" : ACTION[r.action] || r.action || "Looked";
    const facts = [KIND[r.category] || r.category, LANG[r.language]].filter(Boolean).map(esc).join(", ");
    const sendNote = r.send_status === "failed"
      ? `<div class="small"><span class="badge bad">Not sent</span> ${esc(r.send_error || "")}</div>` : "";
    const rate = canRate && r.reply_text
      ? `<div class="row" style="gap:6px;margin-top:6px">
          <button class="btn sm${r.rating === "good" ? " on" : ""}" data-ai-rate="${r.id}:good">${icon("check", "s16")}Good</button>
          <button class="btn sm${r.rating === "bad" ? " on" : ""}" data-ai-rate="${r.id}:bad">${icon("close", "s16")}Wrong</button></div>`
      : "";
    return `<div style="padding:8px 0">
      <div class="row" style="justify-content:space-between;gap:8px;flex-wrap:nowrap">
        <span><span class="badge ${trial ? "info" : "deep"}">${trial ? "Trial" : "Live"}</span> <b>${esc(verb)}</b></span>
        <span class="small muted" data-numeric>${clock(r.created_at)}</span></div>
      ${facts ? `<div class="small muted">${facts}</div>` : ""}${said}
      ${r.reason ? `<div class="small muted">${esc(r.reason)}</div>` : ""}${sendNote}${rate}</div>`;
  }

  // -- Waiting: chats the AI keeps out of ---------------------------------------------------------

  async function waiting() {
    const el = slot("with-staff", $("#waiting-list"));
    if (!el) return;
    let d;
    try {
      d = await api("/api/ai/with-staff");
    } catch (e) {
      el.innerHTML = "";
      return;
    }
    if (!d.ai_on.length || !d.chats.length) { el.innerHTML = ""; return; }
    const cards = d.chats.map((c) => {
      const chat = { id: c.id, channel: c.channel, name: c.customer_name, phone: c.customer_phone };
      const why = c.handed_over ? "The AI handed this chat to staff" : "Staff replied in this chat";
      return `<article class="card chat" data-open="${c.id}">
        <div class="top"><span class="avatar md" aria-hidden="true">${avatarFor(chat)}</span>
          <div class="who"><div class="name">${esc(who(chat))}</div><div class="sub"><span>${esc(CHANNEL[c.channel] || c.channel)}</span>
            ${c.state === "waiting" ? '<span class="badge warn">Waiting</span>' : ""}</div></div></div>
        <div class="facts"><span>${why}</span><span>Back to the AI at ${clock(c.until, true)}</span></div>
        <div class="actions"><button class="btn sm" data-ai-done="${c.id}">${icon("check", "s16")}Done, back to the AI</button></div>
      </article>`;
    }).join("");
    el.innerHTML = `<h3 class="small muted" style="margin:8px 0 0">With staff: the AI stays out of these for ${d.hold_hours} hours, or until marked done</h3>${cards}`;
  }

  // -- One chat: what the AI did --------------------------------------------------------------------

  async function chat(c) {
    const el = slot("chat-ai", $("#chat-status"), "afterend", "");
    if (!el) return;
    let d;
    try {
      d = await api(`/api/conversations/${c.id}/ai`);
    } catch (e) {
      el.innerHTML = "";
      return;
    }
    if (d.mode === "off" && !d.runs.length) { el.innerHTML = ""; return; }
    const held = d.with_staff_until
      ? `<div class="banner info">${icon("hand")}<div class="text"><b>With staff until ${clock(d.with_staff_until, true)}</b>
          The AI stays out of this chat until then.<br><button class="btn sm" data-ai-done="${c.id}">${icon("check", "s16")}Done, back to the AI</button></div></div>`
      : "";
    const [latest, ...older] = d.runs;
    const runs = latest
      ? `<details class="card"${latest.mode === "trial" ? " open" : ""}><summary class="small" style="padding:8px 12px;cursor:pointer">
          AI ${MODE[d.mode].toLowerCase()}: ${esc(ACTION[latest.action] || "looked")} ${clock(latest.created_at)}</summary>
          <div class="body" style="padding-top:0;max-height:40vh;overflow-y:auto">${runLine(latest, d.can_rate)}
            ${older.map((r) => `<div style="border-top:1px solid var(--color-n100)">${runLine(r, d.can_rate)}</div>`).join("")}</div></details>`
      : "";
    el.innerHTML = held + runs;
  }

  // -- Settings: the switches, the rules, the money (managers) ----------------------------------------

  let ai = null;

  function modeButtons(channel, value) {
    return `<div class="segmented" role="group" aria-label="${esc(CHANNEL[channel])} AI">${["off", "trial", "live"].map((m) =>
      `<button class="btn sm${value === m ? " on" : ""}" data-ai-mode="${channel}:${m}">${MODE[m]}</button>`).join("")}</div>`;
  }

  function costCard(k) {
    const m = k.month;
    const row = (label, v) => `<div class="row" style="justify-content:space-between"><span>${label}</span><b data-numeric>${v}</b></div>`;
    return `<div class="card"><div class="head"><h3>AI costs</h3><span class="meta muted">This month</span></div>
      <div class="body list" style="gap:6px">
        ${row("Spent so far", usd(k.month_usd))}
        ${row("At this pace, the whole month", usd(k.projected_usd))}
        ${row("OpenAI", usd(m.ai_usd))}
        ${row(`WhatsApp replies sent (${usd(k.whatsapp_reply_usd)} each)`, `${k.by_channel.whatsapp.sent}, ${usd(k.by_channel.whatsapp.send_usd)}`)}
        ${row("Instagram replies sent (free)", k.by_channel.instagram.sent)}
        ${row("Handed to staff", m.handovers)}
        ${k.month.would_send ? row("Trial replies written", k.month.would_send) : ""}
        ${k.trial_whatsapp_would_cost_usd ? row("Sending the WhatsApp trial replies would have cost", usd(k.trial_whatsapp_would_cost_usd)) : ""}
        <p class="small muted" style="margin:4px 0 0">Today: ${plural(k.today.runs, "chat turn")} looked at, ${usd(k.today.ai_usd + k.today.send_usd)}.</p>
      </div></div>`;
  }

  async function settings() {
    const el = slot("ai-card", $("#shop-settings"), "afterend");
    if (!el) return;
    if (!me || me.role !== "manager") { el.innerHTML = ""; return; }
    try {
      ai = await api("/api/ai");
    } catch (e) {
      el.innerHTML = "";
      return;
    }
    const s = ai.switches;
    const missing = ai.missing.length
      ? `<div class="banner bad">${icon("alert")}<div class="text"><b>Not set up yet</b>Set ${ai.missing.map((n) => `<span class="mono">${esc(n)}</span>`).join(", ")} in Vercel, then redeploy.</div></div>`
      : "";
    el.innerHTML = `
      <div class="card"><div class="head"><h3>AI replies</h3><span class="meta muted">${esc(ai.models.sort)} sorts, ${esc(ai.models.reply)} replies</span></div>
        <div class="body settings">
          ${missing}
          <div class="setting"><div class="what"><label>WhatsApp</label><p class="hint">Trial writes the reply and sends nothing. Live sends it, through Texnity.</p></div>
            <div class="how">${modeButtons("whatsapp", s.mode_whatsapp)}</div></div>
          <div class="setting"><div class="what"><label>Instagram</label><p class="hint">Instagram replies are free.</p></div>
            <div class="how">${modeButtons("instagram", s.mode_instagram)}</div></div>
          ${numberSetting("ai-wait", "Answer once the customer is quiet for", "So a burst of messages gets one answer.", s.wait_seconds, "sec", true, "5")}
          ${numberSetting("ai-hold", "Stay out of a chat after staff step in for", "Or until somebody taps Done, back to the AI.", s.staff_hold_hours, "hours", true, "0.5")}
          ${numberSetting("ai-limit", "Stop sending when this month reaches", "OpenAI and WhatsApp together. Chats then wait for staff as before.", s.monthly_limit_usd, "USD", true, "5")}
          <div class="field" style="padding-top:12px"><label for="ai-rules">Shop rules</label>
            <p class="hint">What the AI may say about delivery, payment, returns and the shop. Anything not here goes to staff.${s.shop_rules_default ? " Drafted from stuffeez.pk; correct it and save." : ""}</p>
            <textarea class="input" id="ai-rules" rows="14" style="width:100%;font-size:14px;line-height:1.45">${esc(s.shop_rules)}</textarea></div>
          <div id="ai-error"></div>
          <div class="row" style="justify-content:flex-end"><button class="btn action" data-ai-save>Save AI settings</button></div>
        </div></div>
      ${costCard(ai.costs)}
      <details class="card" id="ai-runs-card"><summary class="small" style="padding:12px 16px;cursor:pointer">Latest AI decisions, to read and mark</summary>
        <div class="body" id="ai-runs" style="padding-top:0"></div></details>`;
    $("#ai-runs-card").addEventListener("toggle", (ev) => { if (ev.target.open) loadRuns(); });
  }

  async function loadRuns() {
    const box = $("#ai-runs");
    if (!box) return;
    try {
      const d = await api("/api/ai/runs?limit=40");
      box.innerHTML = d.runs.length
        ? d.runs.map((r, i) => `<div style="${i ? "border-top:1px solid var(--color-n100)" : ""}">
            <div class="small" style="padding-top:8px"><a href="/?c=${r.conversation_id}" data-ai-open="${r.conversation_id}">${esc(who({ name: r.customer_name, phone: r.customer_phone, channel: r.channel }))}</a>
            <span class="muted">${esc(CHANNEL[r.channel] || r.channel)}</span></div>${runLine(r, true)}</div>`).join("")
        : '<p class="muted" style="margin:0">Nothing yet. Turn on the trial for a channel, and the next customer turn shows here.</p>';
    } catch (e) {
      box.innerHTML = `<p class="muted">${esc(e.message)}</p>`;
    }
  }

  async function save(extra = {}) {
    const changes = {
      wait_seconds: Math.round(Number($("#ai-wait").value)),
      staff_hold_hours: Number($("#ai-hold").value),
      monthly_limit_usd: Number($("#ai-limit").value),
      shop_rules: $("#ai-rules").value,
      ...extra,
    };
    $("#ai-error").innerHTML = "";
    try {
      await api("/api/ai", { method: "POST", body: JSON.stringify(changes) });
      toast("AI settings saved.", "good");
      settings();
    } catch (e) {
      $("#ai-error").innerHTML = `<div class="banner bad rail" role="alert">${icon("alert")}<div class="text">${esc(e.message)}</div></div>`;
    }
  }

  document.addEventListener("click", async (ev) => {
    const done = ev.target.closest("[data-ai-done]");
    if (done) {
      await api(`/api/ai/chats/${done.dataset.aiDone}/done`, { method: "POST" });
      toast("Back to the AI. It answers this customer's next message.", "good");
      if (latest) waiting();
      if (openChat) loadChat(openChat, true);
      return;
    }
    const rate = ev.target.closest("[data-ai-rate]");
    if (rate) {
      const [id, rating] = rate.dataset.aiRate.split(":");
      const now = rate.classList.contains("on") ? null : rating;
      await api(`/api/ai/runs/${id}/rate`, { method: "POST", body: JSON.stringify({ rating: now }) });
      rate.parentElement.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b === rate && now !== null));
      return;
    }
    const mode = ev.target.closest("[data-ai-mode]");
    if (mode) {
      const [channel, value] = mode.dataset.aiMode.split(":");
      if (value === "live") {
        const cost = channel === "whatsapp" ? ` Each WhatsApp reply costs about ${usd(ai?.costs?.whatsapp_reply_usd || 0.015)}.` : "";
        const ok = await ask({
          title: `Let the AI reply on ${CHANNEL[channel]}?`,
          text: `Customers will get its replies about 30 seconds after they stop typing. Complaints, returns and anything it is unsure of go to staff.${cost}`,
          confirm: "Go live",
        });
        if (!ok) return;
      }
      return save({ [`mode_${channel}`]: value });
    }
    if (ev.target.closest("[data-ai-save]")) return save();
    const open = ev.target.closest("[data-ai-open]");
    if (open) { ev.preventDefault(); showChat(Number(open.dataset.aiOpen)); }
  });

  return {
    // app.js renderWaiting(), each time the Waiting list is drawn.
    waiting,
    // app.js renderChat(), every time the open chat is drawn.
    chat,
    // app.js renderSettings(), once the shop settings are drawn.
    settings,
  };
})();
