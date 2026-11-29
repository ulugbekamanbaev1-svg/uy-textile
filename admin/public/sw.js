/* Uy Textile Admin service worker: Web Push + PWA shell. */
const CACHE_NAME = "uy-admin-shell-v1";
const SHELL_URLS = ["/", "/manifest.webmanifest", "/icon-192.png"];

self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(CACHE_NAME);
      try {
        await cache.addAll(SHELL_URLS);
      } catch (error) {
        // A missing icon must not block the worker.
      }
      await self.skipWaiting();
    })()
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const keys = await caches.keys();
      await Promise.all(
        keys.filter((key) => key !== CACHE_NAME).map((key) => caches.delete(key))
      );
      await self.clients.claim();
    })()
  );
});

self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") {
    self.skipWaiting();
  }
});

self.addEventListener("push", (event) => {
  let payload = {};

  try {
    payload = event.data ? event.data.json() : {};
  } catch (error) {
    payload = {
      title: "Uy Textile",
      body: event.data ? event.data.text() : "Новое уведомление",
    };
  }

  const title = payload.title || "Uy Textile";
  const options = {
    body: payload.body || "Новое уведомление",
    icon: "/icon-192.png",
    badge: "/icon-192.png",
    tag: payload.tag || "uy-textile-order",
    renotify: true,
    requireInteraction: true,
    vibrate: [220, 120, 220],
    silent: false,
    data: {
      url: payload.url || "/",
      payload,
    },
    actions: [{ action: "open", title: "Открыть" }],
  };

  event.waitUntil(
    (async () => {
      await self.registration.showNotification(title, options);

      // Tell every open admin page about the event so it can play the
      // selected melody and refresh the orders list. This is best-effort:
      // when no page is open the OS notification is still shown.
      try {
        const clients = await self.clients.matchAll({
          type: "window",
          includeUncontrolled: true,
        });
        clients.forEach((client) => {
          client.postMessage({ type: "UY_PUSH", payload });
        });
      } catch (error) {
        // ignore
      }

      try {
        const channel = new BroadcastChannel("uy-notifications");
        channel.postMessage({ type: "UY_PUSH", payload });
        channel.close();
      } catch (error) {
        // BroadcastChannel is not available in every browser.
      }
    })()
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = (event.notification.data && event.notification.data.url) || "/";
  const payload = event.notification.data && event.notification.data.payload;

  event.waitUntil(
    (async () => {
      const clients = await self.clients.matchAll({
        type: "window",
        includeUncontrolled: true,
      });

      for (const client of clients) {
        if ("focus" in client) {
          await client.focus();
          try {
            client.postMessage({ type: "UY_PUSH_CLICK", payload });
          } catch (error) {
            // ignore
          }
          return;
        }
      }

      if (self.clients.openWindow) {
        await self.clients.openWindow(target);
      }
    })()
  );
});

self.addEventListener("fetch", (event) => {
  const { request } = event;

  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  // Never cache API calls: admin data must always be fresh.
  if (url.pathname.startsWith("/api/")) return;

  if (request.mode === "navigate") {
    event.respondWith(
      (async () => {
        try {
          return await fetch(request);
        } catch (error) {
          const cached = await caches.match("/");
          if (cached) return cached;
          throw error;
        }
      })()
    );
    return;
  }

  event.respondWith(
    (async () => {
      const cached = await caches.match(request);
      if (cached) return cached;
      const response = await fetch(request);
      if (response && response.ok && response.type === "basic") {
        const cache = await caches.open(CACHE_NAME);
        cache.put(request, response.clone());
      }
      return response;
    })()
  );
});
