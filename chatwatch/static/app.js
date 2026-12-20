// The staff app: sign in with the retail system's Clerk account, see who is
// waiting, mark chats handled, and receive alerts as notifications.
// No build step; plain browser JavaScript. Anything that came from a customer
// (names) is escaped before it touches the page.
"use strict";

const C = window.CHATWATCH || {};
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const TZ = C.businessTz || "Asia/Karachi";

let clerk = null;
let me = null;
let tab = "waiting";
let days = 7;
let last = null;
let timer = null;

function show(id) {
  for (const s of document.querySelectorAll(".screen")) s.hidden = s.id !== id;
}

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast.t);
  toast.t = setTimeout(() => (t.hidden = true), 3500);
}

function dur(seconds) {
  if (seconds == null) return "—";
  let s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s}s`;
  let m = Math.floor(s / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  m = m % 60;
  if (h < 48) return `${h}h ${String(m).padStart(2, "0")}m`;
  return `${Math.floor(h / 24)}d ${h % 24}h`;
}

function clock(iso, withDay = false) {
  if (!iso) return "—";
  const opts = withDay ? { weekday: "short", hour: "2-digit", minute: "2-digit" } : { hour: "2-digit", minute: "2-digit" };
  return new Date(iso).toLocaleString("en-GB", { ...opts, timeZone: TZ });
}

// -- sign-in --------------------------------------------------------------------

function script(src, attrs = {}) {
  return new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.async = true;
    s.crossOrigin = "anonymous";
    for (const [k, v] of Object.entries(attrs)) s.setAttribute(k, v);
    s.src = src;
    s.onload = resolve;
    s.onerror = () => reject(new Error("Could not load the sign-in service. Check the connection."));
    document.head.appendChild(s);
  });
}

// clerk-js 6 ships its screens (the sign-in form) as a separate bundle,
// @clerk/ui 1, which sets window.__internal_ClerkUICtor and is handed to
// Clerk.load(). Both come from the Clerk instance's own frontend API, the
// same versions the retail app's @clerk/react loads.
async function loadClerk() {
  const base = `https://${C.clerkFrontendApi}/npm`;
  await Promise.all([
    script(`${base}/@clerk/clerk-js@6/dist/clerk.browser.js`, { "data-clerk-publishable-key": C.clerkPublishableKey }),
    script(`${base}/@clerk/ui@1/dist/ui.browser.js`),
  ]);
  await window.Clerk.load({ ui: { ClerkUI: window.__internal_ClerkUICtor } });
  return window.Clerk;
}

async function api(path, opts = {}) {
  const token = await clerk.session.getToken();
  const r = await fetch(path, {
    ...opts,
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json", ...(opts.headers || {}) },
  });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(body.detail || `HTTP ${r.status}`), { status: r.status });
  return body;
}

async function route() {
  if (!clerk.user) {
    $("#tabs").hidden = true;
    show("signin");
    clerk.mountSignIn($("#clerk-signin"), { forceRedirectUrl: location.origin + "/" });
    return;
  }
  me = await api("/api/me");
  if (me.status !== "active") {
    $("#tabs").hidden = true;
    $("#pending-id").textContent = me.clerk_user_id;
    $("#pending-name").value = me.display_name || clerk.user.fullName || "";
    show("pending");
    clearTimeout(timer);
    timer = setTimeout(route, 20000);
    return;
  }
  $("#tabs").hidden = false;
  for (const b of document.querySelectorAll("[data-manager]")) b.hidden = me.role !== "manager";
  openTab(tab);
}

// -- tabs -----------------------------------------------------------------------

function openTab(name) {
  tab = name;
  for (const b of document.querySelectorAll("#tabs button")) b.classList.toggle("on", b.dataset.tab === name);
  show(name);
  if (name === "team") return loadTeam();
  if (name === "settings") return renderSettings();
  return refresh();
}

async function refresh() {
  clearTimeout(timer);
  try {
    last = await api(`/api/summary?days=${days}`);
    renderWaiting(last);
    renderStats(last);
  } catch (e) {
    if (e.status === 403) return route();
    toast(e.message);
  }
  if (document.visibilityState === "visible") timer = setTimeout(refresh, 20000);
}

function chatCard(w, compact = false) {
  const late = w.breached ? " late" : "";
  const alerted = w.alerted.map((a) => `<span class="chip">${esc(a)} alerted</span>`).join("");
  const extra = w.wall_waited_seconds - w.business_waited_seconds > 60 ? `<div class="muted small">${dur(w.wall_waited_seconds)} incl. closed</div>` : "";
  const open = w.open_url ? `<a class="button" href="${esc(w.open_url)}" target="_blank" rel="noopener">Open in WhatsApp</a>` : "";
  return `<div class="chat${late}" id="c${w.conversation_id}">
    <div class="head"><div><span class="chan ${esc(w.channel)}">${esc(w.channel)}</span>
      <div class="who">${esc(w.label)}</div></div>
      <div style="text-align:right"><div class="wait">${dur(w.business_waited_seconds)}</div>${extra}</div></div>
    <div class="muted small">since ${clock(w.waiting_since, compact)} · ${w.unanswered} message${w.unanswered === 1 ? "" : "s"} ${alerted}</div>
    <div class="actions">${open}<button data-dismiss="${w.conversation_id}">Handled</button></div>
  </div>`;
}

function renderWaiting(d) {
  const banners = [];
  for (const e of d.health.urgent_events) {
    if (Date.now() - new Date(e.received_at) < 7 * 864e5) banners.push(`${esc(e.kind)} at ${clock(e.received_at, true)} — check the WhatsApp connection.`);
  }
  if (!d.health.tick || Date.now() - new Date(d.health.tick) > 180e3) banners.push("The alert clock has not run for over 3 minutes: nobody is being alerted.");
  $("#banner").innerHTML = banners.map((b) => `<div class="banner">${b}</div>`).join("");

  $("#waiting-list").innerHTML = d.waiting.length ? d.waiting.map((w) => chatCard(w)).join("") : `<div class="empty">Nobody is waiting.</div>`;
  const gu = $("#given-up");
  gu.hidden = !d.given_up.length;
  if (d.given_up.length) {
    $("summary", gu).textContent = `${d.given_up.length} older unanswered chat${d.given_up.length === 1 ? "" : "s"} (no alerts)`;
    $(".list", gu).innerHTML = d.given_up.map((w) => chatCard(w, true)).join("");
  }
  $("#updated").textContent = `Updated ${clock(d.generated_at)} · alert at ${dur(d.thresholds.staff_seconds)}, manager at ${dur(d.thresholds.manager_seconds)} of open time`;

  const focus = new URLSearchParams(location.search).get("c");
  if (focus && $(`#c${focus}`)) $(`#c${focus}`).scrollIntoView({ block: "center" });
  updateNudge();
}

function statCard(name, s, th) {
  if (!s || !s.waits) return `<div class="card"><div class="muted small">${name}</div><div class="muted">No chats yet.</div></div>`;
  return `<div class="card"><div class="muted small">${name}</div>
    <div class="big">${dur(s.median_business)} <span class="muted small">median</span></div>
    <div>${dur(s.p90_business)} <span class="muted small">p90</span></div>
    <div class="small muted">${s.answered} answered · <b style="color:var(--late)">${s.breached_answered}</b> over ${dur(th)} · ${s.unanswered} unanswered${s.dismissed ? ` · ${s.dismissed} handled` : ""}</div>
    <div class="small muted">${s.out_of_hours} came in while closed</div></div>`;
}

function renderStats(d) {
  const th = d.thresholds.staff_seconds;
  $("#range").innerHTML = [1, 7, 30, 90].map((n) => `<button data-days="${n}" class="${n === days ? "on" : ""}">${n} day${n > 1 ? "s" : ""}</button>`).join("");
  $("#stat-cards").innerHTML = [["all", "All"], ["whatsapp", "WhatsApp"], ["instagram", "Instagram"]].map(([k, n]) => statCard(n, d.response_times[k], th)).join("");
  const rows = d.daily.map((r) => {
    const pct = r.waits ? Math.round((100 * r.breached) / r.waits) : 0;
    return `<tr><td>${new Date(r.day + "T00:00:00").toLocaleDateString("en-GB", { weekday: "short", day: "2-digit" })}</td>
      <td><span class="chan ${esc(r.channel)}">${r.channel === "whatsapp" ? "WA" : "IG"}</span></td>
      <td class="num">${r.waits}</td><td class="num">${r.breached}<div class="meter"><span style="width:${pct}%"></span></div></td>
      <td class="num">${r.out_of_hours}</td><td class="num">${r.unanswered}</td></tr>`;
  });
  $("#daily").innerHTML = `<tr><th>Day</th><th>Inbox</th><th class="num">Chats</th><th class="num">Over ${dur(th)}</th><th class="num">Closed</th><th class="num">Open</th></tr>` +
    (rows.join("") || `<tr><td colspan="6" class="muted">No chats recorded yet.</td></tr>`);
  const b = d.baseline.all;
  $("#baseline").innerHTML = b && b.waits
    ? `<div class="cards">${statCard("History import", b, th)}</div>`
    : `<p class="muted">No history imported${d.health.history_progress != null ? ` yet (${d.health.history_progress}% received)` : ""}.</p>`;
  const h = d.health;
  $("#health").textContent = `Last WhatsApp event ${clock(h.last_whatsapp, true)} · last Instagram event ${clock(h.last_instagram, true)} · clock ran ${clock(h.tick)} · queue ${h.pending} pending, ${h.failed} failed · history ${h.history_messages} messages`;
}

// -- team (managers) --------------------------------------------------------------

async function loadTeam() {
  try {
    const d = await api("/api/team");
    $("#team-list").innerHTML = d.members.map((m) => {
      const self = m.clerk_user_id === d.me;
      const name = esc(m.display_name || "(no name yet)");
      const buttons = m.status === "pending"
        ? `<button data-team="${esc(m.clerk_user_id)}" data-action="approve-staff" class="primary">Approve as staff</button>
           <button data-team="${esc(m.clerk_user_id)}" data-action="approve-manager">As manager</button>
           <button data-team="${esc(m.clerk_user_id)}" data-action="remove" class="link">Reject</button>`
        : self ? `<span class="muted small">This is you</span>`
        : `<button data-team="${esc(m.clerk_user_id)}" data-action="${m.role === "manager" ? "approve-staff" : "approve-manager"}">Make ${m.role === "manager" ? "staff" : "manager"}</button>
           <button data-team="${esc(m.clerk_user_id)}" data-action="remove" class="link">Remove</button>`;
      return `<div class="chat"><div class="who">${name}</div>
        <div class="muted small">${esc(m.status)} · ${esc(m.role)} · ${m.devices} phone${m.devices === 1 ? "" : "s"} with alerts</div>
        <div class="row" style="margin-top:8px">${buttons}</div></div>`;
    }).join("") || `<div class="empty">Nobody yet.</div>`;
  } catch (e) {
    toast(e.message);
  }
}

// -- notifications ----------------------------------------------------------------

function isIOS() {
  return /iPhone|iPad|iPod/.test(navigator.userAgent);
}

function standalone() {
  return window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
}

function keyBytes(b64) {
  const pad = "=".repeat((4 - (b64.length % 4)) % 4);
  const raw = atob((b64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from([...raw].map((c) => c.charCodeAt(0)));
}

async function currentSubscription() {
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) return null;
  const reg = await navigator.serviceWorker.ready;
  return reg.pushManager.getSubscription();
}

async function pushOn() {
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
    $("#ios-hint").hidden = !isIOS();
    toast(isIOS() ? "Add this app to the Home Screen first, then open it from there." : "This browser cannot show alerts.");
    return;
  }
  if (!C.vapidPublicKey) return toast("The server has no push key yet.");
  const permission = await Notification.requestPermission();
  if (permission !== "granted") return toast("Notifications are blocked for this site. Allow them in the phone's settings.");
  const reg = await navigator.serviceWorker.ready;
  let sub = await reg.pushManager.getSubscription();
  if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(C.vapidPublicKey) });
  await api("/api/push/subscribe", { method: "POST", body: JSON.stringify(sub.toJSON()) });
  toast("Alerts are on for this phone.");
  renderSettings();
  updateNudge();
}

async function pushOff() {
  const sub = await currentSubscription();
  if (sub) {
    await api("/api/push/unsubscribe", { method: "POST", body: JSON.stringify({ endpoint: sub.endpoint }) }).catch(() => {});
    await sub.unsubscribe();
  }
  toast("Alerts are off for this phone.");
  renderSettings();
}

async function updateNudge() {
  const sub = await currentSubscription().catch(() => null);
  const blocked = "Notification" in window && Notification.permission === "denied";
  $("#push-nudge").hidden = !!sub || blocked;
}

async function renderSettings() {
  if (!me) return;
  $("#me-name").textContent = me.display_name || clerk.user?.fullName || "";
  $("#me-role").textContent = me.role === "manager" ? "Manager: gets escalations and the opening summary." : "Staff: gets an alert when a chat waits too long.";
  const sub = await currentSubscription().catch(() => null);
  const perm = "Notification" in window ? Notification.permission : "unsupported";
  $("#push-state").textContent = sub ? "On for this phone." : perm === "denied" ? "Blocked in the phone's settings for this site." : "Off for this phone.";
  $("#push-on").hidden = !!sub;
  $("#push-off").hidden = !sub;
  $("#push-test").hidden = !sub;
  $("#ios-hint").hidden = !(isIOS() && !standalone());
}

// -- events -------------------------------------------------------------------------

document.addEventListener("click", async (ev) => {
  const t = ev.target.closest("button");
  if (!t) return;
  try {
    if (t.dataset.tab) return openTab(t.dataset.tab);
    if (t.dataset.days) { days = Number(t.dataset.days); return refresh(); }
    if (t.dataset.dismiss) {
      if (!confirm("Mark this chat as handled (answered another way, e.g. by phone)?")) return;
      await api(`/api/conversations/${t.dataset.dismiss}/dismiss`, { method: "POST" });
      return refresh();
    }
    if (t.dataset.team) {
      await api(`/api/team/${encodeURIComponent(t.dataset.team)}`, { method: "POST", body: JSON.stringify({ action: t.dataset.action }) });
      return loadTeam();
    }
    if (t.id === "nudge-on" || t.id === "push-on") return pushOn();
    if (t.id === "push-off") return pushOff();
    if (t.id === "push-test") { await api("/api/push/test", { method: "POST" }); return toast("Test sent. It should arrive in a few seconds."); }
    if (t.id === "pending-save") {
      me = await api("/api/me", { method: "POST", body: JSON.stringify({ display_name: $("#pending-name").value }) });
      return toast("Saved. A manager will approve you.");
    }
    if (t.id === "signout" || t.id === "pending-signout") { await pushOff().catch(() => {}); await clerk.signOut(); return location.reload(); }
  } catch (e) {
    toast(e.message);
  }
});

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && me && me.status === "active" && (tab === "waiting" || tab === "stats")) refresh();
});

(async function start() {
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  if (!C.clerkPublishableKey) {
    $("#loading").innerHTML = "<p>The server has no CLERK_PUBLISHABLE_KEY yet.</p>";
    return;
  }
  try {
    clerk = await loadClerk();
    clerk.addListener(({ user }) => {
      if (user && !me) route();
    });
    await route();
  } catch (e) {
    $("#loading").innerHTML = `<p>${esc(e.message)}</p><button onclick="location.reload()">Try again</button>`;
    show("loading");
  }
})();
