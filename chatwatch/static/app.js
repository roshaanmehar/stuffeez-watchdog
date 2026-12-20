// The staff app: sign in with the retail system's Clerk account, see who is
// waiting, mark chats handled, and receive alerts as notifications.
// Plain browser JavaScript, no build step. It follows serp's design language
// (app.css) and its text rules: sentence case, no em dash, no middle-dot lists,
// "nothing" drawn as a quiet hyphen. Anything that came from a customer is
// escaped before it touches the page.
"use strict";

const C = window.CHATWATCH || {};
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const TZ = C.businessTz || "Asia/Karachi";

// Solar icons, Linear style, exactly as serp/src/components/icons/index.ts
// renders them (stroke 1.8, 24 viewBox, currentColor).
const G = (body, join = "") => `<g fill="none" stroke="currentColor" stroke-linecap="round" ${join}stroke-width="1.8">${body}</g>`;
const ICONS = {
  chat: G('<path d="M22 12C22 17.5228 17.5228 22 12 22C10.4003 22 8.88837 21.6244 7.54753 20.9565C7.19121 20.7791 6.78393 20.72 6.39939 20.8229L4.17335 21.4185C3.20701 21.677 2.32295 20.793 2.58151 19.8267L3.17712 17.6006C3.28001 17.2161 3.22094 16.8088 3.04346 16.4525C2.37562 15.1116 2 13.5997 2 12C2 6.47715 6.47715 2 12 2C17.5228 2 22 6.47715 22 12Z"/><path stroke-linejoin="round" d="M8 12H8.009M11.991 12H12M15.991 12H16"/>'),
  chart: G('<path stroke-linejoin="round" d="M3 22H21"/><path d="M5 19C4.05719 19 3.58579 19 3.29289 18.7071C3 18.4142 3 17.9428 3 17V11C3 10.0572 3 9.58579 3.29289 9.29289C3.58579 9 4.05719 9 5 9C5.94281 9 6.41421 9 6.70711 9.29289C7 9.58579 7 10.0572 7 11V17C7 17.9428 7 18.4142 6.70711 18.7071C6.41421 19 5.94281 19 5 19Z"/><path d="M12 19C11.0572 19 10.5858 19 10.2929 18.7071C10 18.4142 10 17.9428 10 17V7C10 6.05719 10 5.58579 10.2929 5.29289C10.5858 5 11.0572 5 12 5C12.9428 5 13.4142 5 13.7071 5.29289C14 5.58579 14 6.05719 14 7V17C14 17.9428 14 18.4142 13.7071 18.7071C13.4142 19 12.9428 19 12 19Z"/><path d="M19 19C18.0572 19 17.5858 19 17.2929 18.7071C17 18.4142 17 17.9428 17 17V4C17 3.05719 17 2.58579 17.2929 2.29289C17.5858 2 18.0572 2 19 2C19.9428 2 20.4142 2 20.7071 2.29289C21 2.58579 21 3.05719 21 4V17C21 17.9428 21 18.4142 20.7071 18.7071C20.4142 19 19.9428 19 19 19Z"/>'),
  team: G('<circle cx="12" cy="6" r="4"/><path d="M18 9C19.6569 9 21 7.88071 21 6.5C21 5.11929 19.6569 4 18 4"/><path d="M6 9C4.34315 9 3 7.88071 3 6.5C3 5.11929 4.34315 4 6 4"/><ellipse cx="12" cy="17" rx="6" ry="4"/><path d="M20 19C21.7542 18.6153 23 17.6411 23 16.5C23 15.3589 21.7542 14.3847 20 14"/><path d="M4 19C2.24575 18.6153 1 17.6411 1 16.5C1 15.3589 2.24575 14.3847 4 14"/>'),
  user: G('<circle cx="12" cy="6" r="4"/><ellipse cx="12" cy="17" rx="7" ry="4"/>'),
  clock: G('<circle cx="12" cy="12" r="10"/><path stroke-linejoin="round" d="M12 8V12L14.5 14.5"/>'),
  bell: G('<path d="M18.7491 9.70957V9.00496C18.7491 5.13623 15.7274 2 12 2C8.27256 2 5.25087 5.13623 5.25087 9.00496V9.70957C5.25087 10.5552 5.00972 11.3818 4.5578 12.0854L3.45036 13.8095C2.43882 15.3843 3.21105 17.5249 4.97036 18.0229C9.57274 19.3257 14.4273 19.3257 19.0296 18.0229C20.789 17.5249 21.5612 15.3843 20.5496 13.8095L19.4422 12.0854C18.9903 11.3818 18.7491 10.5552 18.7491 9.70957Z"/><path d="M7.5 19C8.15503 20.7478 9.92246 22 12 22C14.0775 22 15.845 20.7478 16.5 19"/>'),
  checkCircle: G('<circle cx="12" cy="12" r="10"/><path stroke-linejoin="round" d="M8.5 12.5L10.5 14.5L15.5 9.5"/>'),
  check: '<path fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M5 13L9 17L19 7"/>',
  phone: '<path fill="none" stroke="currentColor" stroke-linecap="round" stroke-width="1.8" d="M20.0011 19.254C19.6399 19.6343 19.1917 19.9122 18.6763 19.9631C17.0468 20.1239 13.0621 19.9462 8.81536 15.4752C4.81072 11.259 4.09304 7.64546 4.00289 5.96594C3.96765 5.30945 4.25823 4.71766 4.69185 4.26114L6.26145 2.60864C7.13596 1.68795 8.61028 1.8305 9.37326 2.90961L10.6342 4.6931C11.2507 5.56497 11.1841 6.75924 10.4775 7.50311L10.1907 7.80507C10.1907 7.80507 9.10812 8.94484 12.0631 12.0559C15.0181 15.167 16.1007 14.0272 16.1007 14.0272L16.5562 13.5477C17.1858 12.8848 18.1672 12.7486 18.9728 13.2123L20.8833 14.312C22.1102 15.0182 22.3806 16.7489 21.4217 17.7584L20.0011 19.254Z"/>',
  logout: G('<path d="M9.00195 7C9.01406 4.82497 9.11051 3.64706 9.87889 2.87868C10.7576 2 12.1718 2 15.0002 2L16.0002 2C18.8286 2 20.2429 2 21.1215 2.87868C22.0002 3.75736 22.0002 5.17157 22.0002 8L22.0002 16C22.0002 18.8284 22.0002 20.2426 21.1215 21.1213C20.2429 22 18.8286 22 16.0002 22H15.0002C12.1718 22 10.7576 22 9.87889 21.1213C9.11051 20.3529 9.01406 19.175 9.00195 17"/><path stroke-linejoin="round" d="M15 12L2 12M5.5 15L2 12L5.5 9"/>'),
  info: G('<circle cx="12" cy="12" r="10"/><path d="M12 17V11"/><path stroke-linejoin="round" d="M12 8H12.0001"/>'),
  sun: '<g fill="none" stroke="currentColor" stroke-linecap="round" stroke-width="1.8"><circle cx="12" cy="12" r="5"/><path d="M12 2V4"/><path d="M12 20V22"/><path d="M4 12L2 12"/><path d="M22 12L20 12"/><path d="M19.7773 4.22217L17.5553 6.25375"/><path d="M4.22266 4.22217L6.44467 6.25375"/><path d="M6.44531 17.5557L4.22309 19.7779"/><path d="M19.7773 19.7778L17.5553 17.5555"/></g>',
  moon: '<path fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8" d="M12 22C17.5228 22 22 17.5228 22 12C22 11.5373 21.3065 11.4608 21.0672 11.8568C19.9289 13.7406 17.8615 15 15.5 15C11.9101 15 9 12.0899 9 8.5C9 6.13845 10.2594 4.07105 12.1432 2.93276C12.5392 2.69347 12.4627 2 12 2C6.47715 2 2 6.47715 2 12C2 17.5228 6.47715 22 12 22Z"/>',
};

function icon(name, cls = "") {
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" focusable="false" aria-hidden="true" class="solar ${cls}">${ICONS[name]}</svg>`;
}

const SPINNER = '<svg class="spinner" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M12 3a9 9 0 1 0 9 9" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>';

// "Nothing" is drawn one way (serp 21-text): a quiet hyphen, read out as "None".
const NONE = '<span class="none" aria-hidden="true">-</span><span class="sr-only">None</span>';

let clerk = null;
let me = null;
let tab = "waiting";
let days = 7;
let timer = null;

function show(id) {
  for (const s of document.querySelectorAll("main > .screen")) s.hidden = s.id !== id;
}

function toast(msg, tone = "") {
  const t = $("#toast");
  t.className = `toast rail ${tone}`;
  $(".text", t).textContent = msg;
  t.hidden = false;
  clearTimeout(toast.t);
  toast.t = setTimeout(() => (t.hidden = true), tone === "bad" ? 8000 : 4000);
}

function dur(seconds) {
  if (seconds == null) return NONE;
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
  if (!iso) return NONE;
  const opts = withDay ? { weekday: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" } : { hour: "2-digit", minute: "2-digit", hourCycle: "h23" };
  return esc(new Date(iso).toLocaleString("en-GB", { ...opts, timeZone: TZ }));
}

function plural(n, word) {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

function initials(name) {
  const parts = String(name || "").trim().split(/\s+/).filter(Boolean);
  return esc(((parts[0] || "?")[0] + (parts[1] ? parts[1][0] : "")).toUpperCase());
}

const CHANNEL = { whatsapp: "WhatsApp", instagram: "Instagram" };

// -- appearance (same cookie and values as serp) --------------------------------------

function appearance() {
  return (document.cookie.match(/(?:^|; )stuffeez-theme=(light|dark|system)/) || [])[1] || "light";
}

function setAppearance(value) {
  document.cookie = `stuffeez-theme=${value}; Max-Age=31536000; Path=/; SameSite=Lax`;
  const mode = value === "system" ? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light") : value;
  document.documentElement.dataset.mode = mode;
  paintChrome();
}

function paintChrome() {
  const dark = document.documentElement.dataset.mode === "dark";
  $("#mode-icon").innerHTML = icon(dark ? "moon" : "sun");
  $("#mode").setAttribute("aria-pressed", String(dark));
  for (const b of document.querySelectorAll("[data-appearance]")) b.classList.toggle("on", b.dataset.appearance === appearance());
}

// -- sign-in ---------------------------------------------------------------------------

function script(src, attrs = {}) {
  return new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.async = true;
    s.crossOrigin = "anonymous";
    for (const [k, v] of Object.entries(attrs)) s.setAttribute(k, v);
    s.src = src;
    s.onload = resolve;
    s.onerror = () => reject(new Error("The sign-in service did not load. Check the phone's connection and try again."));
    document.head.appendChild(s);
  });
}

// clerk-js 6 ships its screens as a separate bundle, @clerk/ui 1, which sets
// window.__internal_ClerkUICtor and is handed to Clerk.load(): the same two
// files, from the same Clerk instance, that the retail app's @clerk/react loads.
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
  if (!r.ok) throw Object.assign(new Error(body.detail || `The server answered ${r.status}. Try again.`), { status: r.status });
  return body;
}

async function route() {
  if (!clerk.user) {
    $("#tabs").hidden = true;
    $("#tools").hidden = true;
    show("signin");
    clerk.mountSignIn($("#clerk-signin"), { forceRedirectUrl: location.origin + "/" });
    return;
  }
  me = await api("/api/me");
  const name = me.display_name || clerk.user.fullName || "";
  $("#avatar").innerHTML = initials(name);
  $("#tools").hidden = false;
  if (me.status !== "active") {
    $("#tabs").hidden = true;
    $("#title").textContent = "Chats";
    $("#pending-id").textContent = me.clerk_user_id;
    if (!$("#pending-name").value) $("#pending-name").value = name;
    show("pending");
    clearTimeout(timer);
    timer = setTimeout(route, 20000);
    return;
  }
  $("#tabs").hidden = false;
  for (const b of document.querySelectorAll("[data-manager]")) b.hidden = me.role !== "manager";
  openTab(tab);
}

// -- tabs ----------------------------------------------------------------------------

const TITLES = { waiting: "Waiting", stats: "Numbers", team: "Team", settings: "Me" };

function openTab(name) {
  tab = name;
  $("#title").textContent = TITLES[name];
  for (const b of document.querySelectorAll("#tabs button")) {
    b.classList.toggle("on", b.dataset.tab === name);
    b.setAttribute("aria-current", b.dataset.tab === name ? "page" : "false");
  }
  show(name);
  if (name === "team") return loadTeam();
  if (name === "settings") return renderSettings();
  return refresh();
}

async function refresh() {
  clearTimeout(timer);
  try {
    const d = await api(`/api/summary?days=${days}`);
    renderWaiting(d);
    renderStats(d);
  } catch (e) {
    if (e.status === 403) return route();
    toast(e.message, "bad");
  }
  if (document.visibilityState === "visible") timer = setTimeout(refresh, 20000);
}

// -- waiting ---------------------------------------------------------------------------

function chatCard(w, d, quiet = false) {
  const late = w.breached && !quiet;
  const badges = [];
  if (late) badges.push(`<span class="badge bad">Over ${dur(d.thresholds.staff_seconds)}</span>`);
  if (w.alerted.includes("manager")) badges.push('<span class="badge warn">Manager alerted</span>');
  else if (w.alerted.includes("staff")) badges.push('<span class="badge">Staff alerted</span>');
  const closed = w.wall_waited_seconds - w.business_waited_seconds > 60 ? `<span>${dur(w.wall_waited_seconds)} including closed hours</span>` : "";
  const open = w.open_url
    ? `<a class="btn sm" href="${esc(w.open_url)}" target="_blank" rel="noopener">${icon("chat", "s16")}Open in WhatsApp</a>`
    : "";
  return `<article class="card chat${late ? " late rail" : ""}" id="c${w.conversation_id}">
    <div class="top">
      <div class="who"><div class="name">${esc(w.label)}</div>
        <div class="channel">${icon("chat", "s16")}${esc(CHANNEL[w.channel] || w.channel)}</div></div>
      <div class="waited"><strong data-numeric>${dur(w.business_waited_seconds)}</strong><span class="meta muted">waiting</span></div>
    </div>
    <div class="facts"><span>Since ${clock(w.waiting_since, quiet)}</span><span>${plural(w.unanswered, "message")}</span>${closed}${badges.join("")}</div>
    <div class="actions">${open}<button class="btn sm ghost" data-dismiss="${w.conversation_id}">${icon("check", "s16")}Mark handled</button></div>
  </article>`;
}

function renderWaiting(d) {
  const banners = [];
  for (const e of d.health.urgent_events) {
    if (Date.now() - new Date(e.received_at) > 7 * 864e5) continue;
    banners.push(banner("bad", "WhatsApp disconnected", `Missed chats are not being detected since ${clock(e.received_at, true)}. Reconnect the number in YCloud.`));
  }
  if (!d.health.tick || Date.now() - new Date(d.health.tick) > 180e3) {
    banners.push(banner("bad", "Alerts have stopped", "The alert clock has not run for over 3 minutes, so nobody is being alerted."));
  }
  $("#banners").innerHTML = banners.join("");

  $("#waiting-list").innerHTML = d.waiting.length
    ? d.waiting.map((w) => chatCard(w, d)).join("")
    : `<div class="card"><div class="empty"><div class="tile">${icon("checkCircle")}</div>
        <div class="title">Nobody is waiting</div><div class="line">New chats appear here as they arrive.</div></div></div>`;
  const gu = $("#given-up");
  gu.hidden = !d.given_up.length;
  if (d.given_up.length) {
    $("summary", gu).textContent = `${plural(d.given_up.length, "older unanswered chat")}, no longer alerted`;
    $(".list", gu).innerHTML = d.given_up.map((w) => chatCard(w, d, true)).join("");
  }
  $("#updated").textContent = `Updated ${new Date(d.generated_at).toLocaleTimeString("en-GB", { timeZone: TZ, hourCycle: "h23" })}. Staff are alerted at ${dur(d.thresholds.staff_seconds)} and the manager at ${dur(d.thresholds.manager_seconds)}, counting open hours only.`;

  const focus = new URLSearchParams(location.search).get("c");
  const el = focus && document.getElementById(`c${focus}`);
  if (el) {
    el.classList.add("highlight");
    el.scrollIntoView({ block: "center" });
  }
  updateNudge();
}

function banner(tone, title, text) {
  return `<div class="banner ${tone}">${icon("info")}<div class="text"><b>${esc(title)}</b>${text}</div></div>`;
}

// -- numbers ---------------------------------------------------------------------------

function figure(label, value, strong = false) {
  return `<div class="figure"><div class="label">${label}</div><div class="value${strong ? " strong" : ""}" data-numeric>${value}</div></div>`;
}

function statCard(title, s, th) {
  if (!s || !s.waits) {
    return `<div class="card"><div class="head"><h3>${title}</h3></div><div class="body muted">No chats in this period.</div></div>`;
  }
  const figs = [
    figure("Median first reply", dur(s.median_business), true),
    figure("9 in 10 within", dur(s.p90_business), true),
    figure("Answered", s.answered),
    figure(`Over ${dur(th)}`, s.breached_answered),
    figure("Unanswered", s.unanswered),
    figure("While closed", s.out_of_hours),
  ];
  if (s.dismissed) figs.push(figure("Marked handled", s.dismissed));
  return `<div class="card"><div class="head"><h3>${title}</h3><span class="count">${s.waits}</span></div>
    <div class="body figures">${figs.join("")}</div></div>`;
}

function renderStats(d) {
  const th = d.thresholds.staff_seconds;
  const names = { 1: "Today", 7: "7 days", 30: "30 days", 90: "90 days" };
  $("#range").innerHTML = [1, 7, 30, 90].map((n) => `<button class="btn sm${n === days ? " on" : ""}" data-days="${n}">${names[n]}</button>`).join("");
  $("#stat-cards").innerHTML = [["all", "All chats"], ["whatsapp", "WhatsApp"], ["instagram", "Instagram"]]
    .filter(([k]) => k === "all" || (d.response_times[k] && d.response_times[k].waits))
    .map(([k, n]) => statCard(n, d.response_times[k], th)).join("");

  const rows = d.daily.map((r) => {
    const pct = r.waits ? Math.round((100 * r.breached) / r.waits) : 0;
    const day = new Date(r.day + "T00:00:00").toLocaleDateString("en-GB", { weekday: "short", day: "numeric" });
    return `<tr><td>${esc(day)}</td><td>${esc(CHANNEL[r.channel] || r.channel)}</td><td class="num">${r.waits}</td>
      <td class="num">${r.breached}<div class="meter" role="img" aria-label="${pct}% over"><span style="width:${pct}%"></span></div></td>
      <td class="num">${r.out_of_hours}</td><td class="num">${r.unanswered}</td></tr>`;
  });
  $("#daily").innerHTML = `<thead><tr><th>Day</th><th>Inbox</th><th class="num">Chats</th><th class="num">Over ${dur(th)}</th><th class="num">Closed</th><th class="num">Open</th></tr></thead>
    <tbody>${rows.join("") || `<tr><td colspan="6" class="muted">No chats in this period.</td></tr>`}</tbody>`;

  const b = d.baseline.all;
  $("#baseline").innerHTML = b && b.waits
    ? `<div class="head"><h3>Before the watchdog</h3><span class="count">${b.waits}</span></div><div class="body figures">
        ${figure("Median first reply", dur(b.median_business), true)}${figure("9 in 10 within", dur(b.p90_business), true)}
        ${figure(`Answered after ${dur(th)}`, b.breached_answered)}${figure("Never answered", b.unanswered)}</div>`
    : `<div class="head"><h3>Before the watchdog</h3></div><div class="body muted">${d.health.history_progress != null
        ? `The chat history is ${esc(d.health.history_progress)}% received.` : "The chat history arrives once WhatsApp is connected."}</div>`;

  const h = d.health;
  const kv = (k, v) => `<div class="kv"><dt>${k}</dt><dd data-numeric>${v}</dd></div>`;
  $("#health").innerHTML = kv("Last WhatsApp message", clock(h.last_whatsapp, true)) + kv("Last Instagram message", clock(h.last_instagram, true)) +
    kv("Alert clock last ran", clock(h.tick, true)) + kv("Waiting to be processed", h.pending) + kv("Failed to process", h.failed) +
    kv("History messages", h.history_messages);
}

// -- team (managers) --------------------------------------------------------------------

async function loadTeam() {
  try {
    const d = await api("/api/team");
    $("#team-list").innerHTML = d.members.map((m) => {
      const self = m.clerk_user_id === d.me;
      const id = esc(m.clerk_user_id);
      const badges = [`<span class="badge${m.role === "manager" ? " deep" : ""}">${m.role === "manager" ? "Manager" : "Staff"}</span>`];
      if (m.status === "pending") badges.push('<span class="badge warn">Waiting for approval</span>');
      const actions = m.status === "pending"
        ? `<button class="btn sm action" data-team="${id}" data-action="approve-staff">Approve</button>
           <button class="btn sm" data-team="${id}" data-action="approve-manager">Approve as manager</button>
           <button class="btn sm ghost" data-team="${id}" data-action="remove">Reject</button>`
        : self ? ""
        : `<button class="btn sm" data-team="${id}" data-action="${m.role === "manager" ? "approve-staff" : "approve-manager"}">Make ${m.role === "manager" ? "staff" : "manager"}</button>
           <button class="btn sm ghost" data-team="${id}" data-action="remove">Remove</button>`;
      return `<div class="card"><div class="body list" style="gap:12px">
        <div class="row" style="gap:12px;flex-wrap:nowrap"><span class="avatar md" aria-hidden="true">${initials(m.display_name)}</span>
          <div style="flex:1;min-width:0"><div style="font-weight:600">${m.display_name ? esc(m.display_name) : NONE}${self ? ' <span class="muted small">(you)</span>' : ""}</div>
          <div class="row" style="gap:6px">${badges.join("")}<span class="small muted">${plural(Number(m.devices), "phone")} with alerts</span></div></div></div>
        ${actions ? `<div class="row">${actions}</div>` : ""}</div></div>`;
    }).join("") || `<div class="card"><div class="empty"><div class="tile">${icon("team")}</div><div class="title">Nobody yet</div>
      <div class="line">Staff appear here after they first sign in.</div></div></div>`;
  } catch (e) {
    toast(e.message, "bad");
  }
}

// -- notifications ----------------------------------------------------------------------

const isIOS = () => /iPhone|iPad|iPod/.test(navigator.userAgent);
const standalone = () => matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;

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
    return toast(isIOS() ? "Add Chats to the Home Screen first, then open it from there." : "This browser cannot show alerts. Use Chrome on Android.", "bad");
  }
  if (!C.vapidPublicKey) return toast("The server has no push key yet. Set VAPID_PUBLIC_KEY in Vercel.", "bad");
  const permission = await Notification.requestPermission();
  if (permission !== "granted") return toast("Notifications are blocked for this site. Allow them in the phone's settings, then try again.", "bad");
  const reg = await navigator.serviceWorker.ready;
  let sub = await reg.pushManager.getSubscription();
  if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(C.vapidPublicKey) });
  await api("/api/push/subscribe", { method: "POST", body: JSON.stringify(sub.toJSON()) });
  toast("Alerts turned on for this phone", "good");
  renderSettings();
  updateNudge();
}

async function pushOff() {
  const sub = await currentSubscription();
  if (sub) {
    await api("/api/push/unsubscribe", { method: "POST", body: JSON.stringify({ endpoint: sub.endpoint }) }).catch(() => {});
    await sub.unsubscribe();
  }
}

async function updateNudge() {
  const sub = await currentSubscription().catch(() => null);
  const blocked = "Notification" in window && Notification.permission === "denied";
  $("#nudge").hidden = !!sub || blocked;
}

async function renderSettings() {
  paintChrome();
  if (!me) return;
  const name = me.display_name || clerk.user?.fullName || "";
  $("#me-avatar").innerHTML = initials(name);
  $("#me-name").innerHTML = name ? esc(name) : NONE;
  $("#me-role").innerHTML = me.role === "manager"
    ? '<span class="badge deep">Manager</span> <span class="small muted">Escalations, the opening summary and connection problems</span>'
    : '<span class="badge">Staff</span> <span class="small muted">An alert when a chat waits too long</span>';
  const sub = await currentSubscription().catch(() => null);
  const perm = "Notification" in window ? Notification.permission : "unsupported";
  $("#push-state").textContent = sub ? "On for this phone." : perm === "denied" ? "Blocked in the phone's settings for this site." : "Off for this phone.";
  $("#push-on").hidden = !!sub;
  $("#push-off").hidden = !sub;
  $("#push-test").hidden = !sub;
  $("#ios-hint").hidden = !(isIOS() && !standalone());
}

// -- events ---------------------------------------------------------------------------------

document.addEventListener("click", async (ev) => {
  const t = ev.target.closest("button");
  if (!t) return;
  try {
    if (t.dataset.tab) return openTab(t.dataset.tab);
    if (t.dataset.days) { days = Number(t.dataset.days); return refresh(); }
    if (t.dataset.appearance) return setAppearance(t.dataset.appearance);
    if (t.id === "mode") return setAppearance(document.documentElement.dataset.mode === "dark" ? "light" : "dark");
    if (t.dataset.dismiss) {
      if (!confirm("Mark this chat handled? Use this when it was answered another way, such as a phone call.")) return;
      await api(`/api/conversations/${t.dataset.dismiss}/dismiss`, { method: "POST" });
      toast("Chat marked handled", "good");
      return refresh();
    }
    if (t.dataset.team) {
      await api(`/api/team/${encodeURIComponent(t.dataset.team)}`, { method: "POST", body: JSON.stringify({ action: t.dataset.action }) });
      return loadTeam();
    }
    if (t.dataset.push === "on") return pushOn();
    if (t.dataset.push === "off") { await pushOff(); toast("Alerts turned off for this phone"); return renderSettings(); }
    if (t.dataset.push === "test") { await api("/api/push/test", { method: "POST" }); return toast("Test alert sent. It arrives in a few seconds.", "good"); }
    if (t.id === "pending-save") {
      me = await api("/api/me", { method: "POST", body: JSON.stringify({ display_name: $("#pending-name").value }) });
      return toast("Name saved", "good");
    }
    if (t.id === "signout") { await pushOff().catch(() => {}); await clerk.signOut(); return location.reload(); }
  } catch (e) {
    toast(e.message, "bad");
  }
});

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && me && me.status === "active" && (tab === "waiting" || tab === "stats")) refresh();
});

(async function start() {
  $("#loading").innerHTML = SPINNER;
  $("#signout").innerHTML = icon("logout");
  for (const b of document.querySelectorAll("#tabs button")) b.insertAdjacentHTML("afterbegin", icon(b.dataset.icon));
  paintChrome();
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  if (!C.clerkPublishableKey) {
    $("#loading").innerHTML = '<p class="muted">The server has no CLERK_PUBLISHABLE_KEY yet. Set it in Vercel.</p>';
    return;
  }
  try {
    clerk = await loadClerk();
    clerk.addListener(({ user }) => {
      if (user && !me) route();
    });
    await route();
  } catch (e) {
    $("#loading").innerHTML = `<div class="empty"><div class="tile">${icon("info")}</div><div class="title">Chats did not open</div>
      <div class="line">${esc(e.message)}</div><button class="btn" onclick="location.reload()">Try again</button></div>`;
    show("loading");
  }
})();
