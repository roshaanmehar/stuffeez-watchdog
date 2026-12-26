// Alerts additions to the staff app, kept apart from app.js so the lanes merge
// cleanly. Loaded after app.js and uses its helpers (api, esc, clock, dur,
// plural, me, NONE). app.js calls in through window.AlertsMore at the points
// named below; nothing here runs on its own.
"use strict";

window.AlertsMore = (() => {
  // A container of our own right after `anchor`, made once.
  function slot(id, anchor) {
    let el = document.getElementById(id);
    if (!el && anchor) {
      el = document.createElement("div");
      el.id = id;
      el.className = "list";
      anchor.insertAdjacentElement("afterend", el);
    }
    return el;
  }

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
  };
})();
