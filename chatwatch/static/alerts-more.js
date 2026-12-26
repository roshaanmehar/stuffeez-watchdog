// Alerts additions to the staff app, kept apart from app.js so the lanes merge
// cleanly. Loaded after app.js and uses its helpers (api, esc, clock, plural,
// toast, icon, me, NONE, TZ, currentSubscription). app.js calls in through
// window.AlertsMore at the points named below; nothing here runs on its own.
// Same text rules as app.js: sentence case, no em dash, "nothing" as NONE.
"use strict";

window.AlertsMore = (() => {
  // A container of our own beside `anchor`, made once.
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

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  // Seconds to the precision a timing needs: 1.4s, 38s, 2m 05s, 1h 04m.
  function span(sec) {
    if (sec == null) return NONE;
    const s = Math.max(0, sec);
    if (s < 10) return `${s.toFixed(1)}s`;
    if (s < 60) return `${Math.round(s)}s`;
    const m = Math.floor(s / 60);
    if (m < 60) return `${m}m ${String(Math.round(s % 60)).padStart(2, "0")}s`;
    return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
  }

  function seconds(iso, from) {
    return iso && from ? (new Date(iso) - new Date(from)) / 1000 : null;
  }

  function time(iso) {
    if (!iso) return NONE;
    return esc(new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23", timeZone: TZ }));
  }

  // -- one chat: how fast each alert reached each phone ----------------------------------------

  const ALERT_TITLE = { staff: "Alert to staff", manager: "Escalation to managers" };
  const TAPS = { ack: "tapped On it", open: "tapped Show chat", alert: "opened the alert" };
  let chatId = null;

  function phoneLine(p) {
    const who = `${esc(p.name)} <span class="muted">${esc(p.device || "")}</span>`;
    let what;
    if (!p.accepted) what = `<span class="badge bad">Not delivered</span> the push service refused it (${esc(p.error)})`;
    else if (p.shown_seconds != null) what = `shown after <b data-numeric>${span(p.shown_seconds)}</b>`;
    else if (p.not_shown) what = '<span class="badge bad">Not shown</span> notifications are off on this phone';
    else if (Date.now() - new Date(p.sent_at) < 600e3) what = '<span class="muted">not shown yet</span>';
    else what = '<span class="badge warn">Never shown</span>';
    const tap = p.tapped_seconds != null ? `, ${TAPS[p.tap_action] || "tapped"} after <b data-numeric>${span(p.tapped_seconds)}</b>` : "";
    return `<li class="small">${who}: ${what}${tap}</li>`;
  }

  function timelineHtml(t) {
    if (!t) return '<p class="small muted" style="margin:0">Nothing has waited in this chat yet.</p>';
    const t0 = t.started_at;
    const row = (at, title, detail = "") => `<li><div class="row" style="justify-content:space-between;gap:8px;flex-wrap:nowrap">
        <span>${title}</span><span class="small muted" data-numeric>${time(at)}${at !== t0 ? ` <b>+${span(seconds(at, t0))}</b>` : ""}</span></div>${detail}</li>`;
    const rows = [row(t0, "Customer wrote")];
    if (t.received_at) rows.push(row(t.received_at, "Reached Chats"));
    let rounds = 0;
    for (const a of t.alerts) {
      rounds += a.kind === "staff" ? 1 : 0;
      const title = a.kind === "staff" && rounds > 1 ? `Alert to staff again (${rounds})` : ALERT_TITLE[a.kind] || "Alert";
      const phones = a.phones.length
        ? `<ul class="list" style="gap:4px;margin:6px 0 0;padding-left:16px">${a.phones.map(phoneLine).join("")}</ul>`
        : `<p class="small muted" style="margin:4px 0 0">Sent to ${plural(a.recipients || 0, "phone")}, before phones reported back.</p>`;
      rows.push(row(a.sent_at, title, phones));
    }
    for (const k of t.acks) rows.push(row(k.acked_at, `${esc(k.name)} is on it`));
    if (t.answered_at) rows.push(row(t.answered_at, t.answer_type === "dismissed" ? "Marked handled" : "Replied"));
    const none = !t.alerts.length && t.answered_at ? '<p class="small muted" style="margin:0">Answered before any alert was due.</p>' : "";
    return `<ol class="list" style="gap:10px;margin:0;padding:0;list-style:none">${rows.join("")}</ol>${none}`;
  }

  async function fillTimeline(box) {
    try {
      const d = await api(`/api/conversations/${chatId}/timeline`);
      box.innerHTML = timelineHtml(d.timeline);
    } catch (e) {
      box.innerHTML = `<p class="small muted" style="margin:0">${esc(e.message)}</p>`;
    }
  }

  function chat(c) {
    const el = slot("chat-speed", $("#chat-status"), "afterend", "chatstatus");
    if (!el) return;
    if (chatId !== c.id || !el.firstChild) {
      chatId = c.id;
      el.innerHTML = `<details class="card" id="chat-speed-panel"><summary class="small" style="padding:8px 12px;cursor:pointer">Alert timeline</summary>
        <div class="body" id="chat-speed-body" style="padding-top:0;max-height:40vh;overflow-y:auto"></div></details>`;
      $("#chat-speed-panel").addEventListener("toggle", (ev) => { if (ev.target.open) fillTimeline($("#chat-speed-body")); });
      return;
    }
    if ($("#chat-speed-panel").open) fillTimeline($("#chat-speed-body")); // keep it current while open
  }

  // -- Team: how fast alerts reach each phone (managers) ----------------------------------------

  let speedDays = 7;

  async function team() {
    const el = slot("speed-card", $("#team-list"), "beforebegin");
    if (!el || !me || me.role !== "manager") return;
    let d;
    try {
      d = await api(`/api/speed?days=${speedDays}`);
    } catch (e) {
      el.innerHTML = "";
      return;
    }
    const range = [1, 7, 30].map((n) => `<button class="btn sm${n === d.days ? " on" : ""}" data-speed-days="${n}">${n === 1 ? "Today" : `${n} days`}</button>`).join("");
    // One block per phone rather than a table: seven columns do not fit a phone.
    const rows = d.phones.map((p, i) => {
      const missed = p.missed + p.not_shown + p.refused;
      const facts = [`${p.sent} sent, ${p.shown} shown, ${missed} missed.`];
      if (p.slowest != null) facts.push(`Slowest ${span(p.slowest)}.`);
      if (p.last_shown) facts.push(`Last shown ${clock(p.last_shown, true)}.`);
      const fix = p.advice
        ? `<div class="small" style="margin-top:6px"><span class="badge ${p.tone === "bad" ? "bad" : "warn"}">${p.tone === "bad" ? "Needs fixing" : "Check"}</span> ${esc(p.advice)}</div>`
        : "";
      return `<div style="padding:10px 0;${i ? "border-top:1px solid var(--color-n100)" : ""}">
        <div class="row" style="justify-content:space-between;gap:12px;flex-wrap:nowrap">
          <div style="min-width:0"><div style="font-weight:600">${esc(p.name)}</div><div class="small muted">${esc(p.device || "")}</div></div>
          <div style="text-align:right"><div style="font-weight:600" data-numeric>${span(p.typical)}</div><div class="small muted">typical</div></div>
        </div>
        <div class="small muted" data-numeric style="margin-top:4px">${facts.join(" ")}</div>${fix}</div>`;
    }).join("");
    el.innerHTML = `<div class="card"><div class="head"><h3>Alert speed</h3><div class="segmented" role="group" aria-label="Period">${range}</div></div>
      ${d.phones.length
        ? `<div class="body" style="padding-top:2px;padding-bottom:2px">${rows}</div>`
        : '<div class="body muted">No alerts sent in this period. A test alert from Settings counts.</div>'}
      <div class="foot meta muted">From the server sending an alert to the phone reporting it on screen, by our clock. Missed means not shown after 10 minutes, refused by the push service, or blocked on the phone.
        ${d.clock && d.clock.last_run_at
          ? `The 10-second alert clock last ran at ${time(d.clock.last_run_at)}${d.clock.due_at ? `; the next alert is due at ${time(d.clock.due_at)}` : ""}.`
          : "The 10-second alert clock has not run yet, so alerts come from the once-a-minute check."}</div></div>`;
  }

  // -- Settings: a test alert, timed ------------------------------------------------------------

  function testLine(html) {
    const el = slot("push-timing", $("#push-state"), "afterend", "small muted");
    if (el) el.innerHTML = html;
  }

  async function test() {
    const sub = await currentSubscription().catch(() => null);
    const r = await api("/api/alerts/test", { method: "POST", body: JSON.stringify({ endpoint: sub ? sub.endpoint : null }) });
    if (!r.keys.length) return toast("The push service did not take the test alert. Turn alerts off and on again.", "bad");
    toast("Test alert sent. Waiting for this phone to show it.");
    testLine("Test alert sent. Waiting for this phone to show it.");
    const started = Date.now();
    for (let i = 0; Date.now() - started < 60000; i++) {
      await sleep(i < 15 ? 1000 : 3000);
      const d = await api(`/api/alerts/test/${encodeURIComponent(r.keys[0])}`).catch(() => null);
      if (d && d.shown_seconds != null) {
        testLine(`Last test: shown ${span(d.shown_seconds)} after the server sent it, at ${time(d.shown_at)}.`);
        return toast(`Shown on this phone ${span(d.shown_seconds)} after the server sent it.`, "good");
      }
      if (d && d.not_shown) {
        testLine("Last test: it reached this phone, which is not allowed to show it.");
        return toast("The alert reached this phone but notifications are off for this site. Allow them in the phone's settings.", "bad");
      }
    }
    testLine("Last test: not shown within a minute.");
    toast("This phone has not shown the test alert after a minute. Check battery saving and notification settings.", "bad");
  }

  document.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-speed-days]");
    if (b) { speedDays = Number(b.dataset.speedDays); team(); }
  });

  // -- Settings: what Texnity has sent (managers) ------------------------------------------

  async function texnityCard() {
    const el = slot("texnity-card", $("#shop-settings"));
    if (!el) return;
    if (!me || me.role !== "manager") { el.innerHTML = ""; return; }
    let d;
    try {
      d = await api("/api/texnity");
    } catch (e) {
      el.innerHTML = "";
      return;
    }
    const url = `${location.origin}/webhooks/texnity/`;
    let body;
    if (!d.ready) {
      body = `<p style="margin:0">Not set up yet. Set <span class="mono">TEXNITY_WEBHOOK_TOKEN</span> in Vercel to at least ${d.min_token} random characters and redeploy.
        Then give Texnity the address <span class="mono">${esc(url)}</span> followed by that value.</p>`;
    } else if (!d.events) {
      body = `<p style="margin:0">Ready. Nothing has arrived yet. In Texnity, add the webhook address
        <span class="mono">${esc(url)}</span> followed by the token, and turn on every message and chat event.</p>`;
    } else {
      const rows = d.by_event.map((e) => `<tr><td>${e.event ? `<span class="mono">${esc(e.event)}</span>` : '<span class="muted">No event name</span>'}</td>
        <td class="num">${e.n}</td><td class="num">${clock(e.last_at, true)}</td></tr>`).join("");
      const shapes = Object.keys(d.shapes).length
        ? `<details><summary class="small muted">What the events look like, with every value left out</summary>
            <pre class="mono small" style="white-space:pre-wrap;margin:8px 0 0">${esc(JSON.stringify(d.shapes, null, 2))}</pre></details>`
        : "";
      body = `<p style="margin:0">${plural(d.events, "event")} kept, the last at ${clock(d.last_at, true)}. They are stored and not read yet: these chats do not alert until the WhatsApp reader for Texnity is built.</p>
        <div class="scroll"><table><thead><tr><th>Event</th><th class="num">Kept</th><th class="num">Last</th></tr></thead><tbody>${rows}</tbody></table></div>
        <p class="small muted" style="margin:0">Headers that may carry a signature: ${d.signature_headers.length ? d.signature_headers.map((h) => `<span class="mono">${esc(h)}</span>`).join(", ") : NONE}</p>
        ${shapes}`;
    }
    el.innerHTML = `<div class="card"><div class="head"><h3>WhatsApp through Texnity</h3><span class="badge info">Capture only</span></div>
      <div class="body list">${body}</div></div>`;
  }

  return {
    // app.js renderSettings(), once the shop settings are drawn.
    settings() { texnityCard(); },
    // app.js renderChat(), every time the open chat is drawn.
    chat,
    // app.js loadTeam(), once the team list is drawn.
    team,
    // app.js, the Send a test alert button.
    test,
  };
})();
