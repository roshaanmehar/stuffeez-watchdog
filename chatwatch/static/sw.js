// Service worker: shows alerts pushed by the server, even when the app is closed.
// A chat alert carries two buttons: On it (stops the repeats for everybody,
// without opening the app) and Show chat. Tapping the alert itself opens the chat.
"use strict";

importScripts("/alerts-sw.js"); // tells the server when each alert is shown and tapped

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

// Android vibration patterns, in milliseconds of buzz and pause. The sound is
// the phone's notification sound for this site; Chrome does not let a page pick it.
const BUZZ = [250, 120, 250];
const LOUD = [700, 200, 700, 200, 700, 200, 1400, 300, 1400];

self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch (e) {
    data = { title: "Chats", body: event.data ? event.data.text() : "" };
  }
  const chat = (data.kind === "staff" || data.kind === "manager") && data.conversation_id;
  const loud = data.loud || data.kind === "account" || data.kind === "silence";
  const actions = chat
    ? [...(data.ack_url ? [{ action: "ack", title: "On it" }] : []), { action: "open", title: "Show chat" }]
    : [];
  event.waitUntil(
    self.registration.showNotification(data.title || "Chats", {
      body: data.body || "",
      tag: data.tag || "chatwatch",
      renotify: true, // ring again when a repeat replaces the last alert for this chat
      requireInteraction: loud || data.kind === "manager",
      vibrate: loud ? LOUD : BUZZ,
      silent: false,
      icon: "/static/icon-192.png",
      badge: "/static/badge-96.png",
      actions,
      data: { url: data.url || "/", ack: data.ack_url || null, chat: chat || null, receipt: data.receipt_url || null },
    }).then(() => self.alertShown(data), (e) => self.alertNotShown(data, e))
  );
});

async function focusApp(url, chat) {
  const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
  for (const w of windows) {
    if (w.url.startsWith(self.location.origin) && "focus" in w) {
      await w.focus();
      if (chat) w.postMessage({ type: "open", chat });
      else w.navigate(url).catch(() => {});
      return;
    }
  }
  await self.clients.openWindow(url);
}

async function tellApps(message) {
  for (const w of await self.clients.matchAll({ type: "window", includeUncontrolled: true })) w.postMessage(message);
}

self.addEventListener("notificationclick", (event) => {
  const n = event.notification;
  const { url, ack, chat } = n.data || {};
  const full = new URL(url || "/", self.location.origin).href;
  n.close();
  if (event.action === "ack" && ack) {
    event.waitUntil(
      fetch(ack, { method: "POST" })
        .then((r) => {
          if (!r.ok) throw new Error(String(r.status));
          return tellApps({ type: "acked", chat });
        })
        // Expired or refused: open the chat so the person can take it there.
        .catch(() => focusApp(full, chat))
    );
    return;
  }
  event.waitUntil(focusApp(full, chat));
});

// A pass-through fetch handler: some browsers only offer "Install" when one exists.
self.addEventListener("fetch", () => {});
