// The service worker, only for notifications: it keeps no copy of the page and never stands between the page and the
// office. An iPhone shows a push by itself (Declarative Web Push, see push.py). A browser that does not know that
// hands it to this file, which shows it, and answers the tap on it.

self.addEventListener("install", () => self.skipWaiting());                       // a new one does not wait for the old
self.addEventListener("activate", event => event.waitUntil(self.clients.claim()));

self.addEventListener("push", event => {
  let message = {};
  try { message = event.data.json() || {}; } catch (e) {}
  const { title, body, navigate, tag } = message.notification || {}, count = Number(message.app_badge);
  // every push has to show something, also one that cannot be read
  const shown = self.registration.showNotification(title || "Agent office", { body: body || "", icon: "/icons/icon-192.png",
    data: { navigate: navigate || "/#inbox" }, ...(tag ? { tag, renotify: true } : {}) });
  const badge = message.app_badge === undefined || !(count >= 0) || !self.navigator.setAppBadge ? null
    : (count ? self.navigator.setAppBadge(count) : self.navigator.clearAppBadge()).catch(() => {});
  event.waitUntil(Promise.all([shown, badge]));
});

self.addEventListener("notificationclick", event => {
  event.notification.close();
  event.waitUntil(open(event.notification.data?.navigate || "/#inbox"));
});

// The app that is open comes to the front and goes to the question itself: loading it again would lose what is half typed.
async function open(address) {
  let url;
  try { url = new URL(address, self.location.origin); } catch (e) { url = new URL("/#inbox", self.location.origin); }
  if (url.origin !== self.location.origin) return;
  const pages = (await self.clients.matchAll({ type: "window", includeUncontrolled: true })).filter(c => new URL(c.url).pathname === "/");
  const page = pages.find(c => c.focused) || pages.find(c => c.visibilityState === "visible") || pages[0];
  if (!page) return void await self.clients.openWindow(url.href);
  page.postMessage({ navigate: url.hash });
  try { await page.focus(); } catch (e) {}
}
