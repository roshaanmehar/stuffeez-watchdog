// Service worker: shows alerts pushed by the server, even when the app is closed,
// and opens the app on the right chat when one is tapped.
"use strict";

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch (e) {
    data = { title: "Chat watchdog", body: event.data ? event.data.text() : "" };
  }
  const urgent = data.kind === "manager" || data.kind === "account" || data.kind === "silence";
  event.waitUntil(
    self.registration.showNotification(data.title || "Chat watchdog", {
      body: data.body || "",
      tag: data.tag || "chatwatch",
      renotify: true, // buzz again even when it replaces an earlier alert
      requireInteraction: urgent,
      icon: "/static/icon-192.png",
      badge: "/static/badge-96.png",
      data: { url: data.url || "/" },
    })
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = new URL(event.notification.data?.url || "/", self.location.origin).href;
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((windows) => {
      for (const w of windows) {
        if (w.url.startsWith(self.location.origin) && "focus" in w) {
          w.navigate(url).catch(() => {});
          return w.focus();
        }
      }
      return self.clients.openWindow(url);
    })
  );
});

// A pass-through fetch handler: some browsers only offer "Install" when one exists.
self.addEventListener("fetch", () => {});
