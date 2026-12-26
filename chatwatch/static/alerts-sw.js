// Imported by sw.js. Tells the server how fast each alert reached this phone:
// once the notification is on screen (or the phone refused to show it), and
// when somebody taps it. Each alert carries its own signed receipt link
// (chatwatch/deliveries.py), so no sign-in is needed. The server times these
// on its own clock; the phone's clock goes along but is not trusted.
"use strict";

function alertReceipt(url, event, extra = "") {
  if (!url) return Promise.resolve();
  return fetch(`${url}&e=${event}&at=${Date.now()}${extra}`, { method: "POST", keepalive: true }).catch(() => {});
}

self.alertShown = (data) => alertReceipt(data && data.receipt_url, "shown");

// showNotification failed: notifications are off for this site on this phone.
self.alertNotShown = (data) => alertReceipt(data && data.receipt_url, "not_shown");

self.addEventListener("notificationclick", (event) => {
  const url = event.notification.data && event.notification.data.receipt;
  if (url) event.waitUntil(alertReceipt(url, "tapped", `&a=${event.action || "alert"}`));
});
