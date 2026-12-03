/* JARVIS's service worker: notifications on the phone, and a quick start.
 *
 * - push: JARVIS's notifications (reminders, "Rest's up", "JARVIS answered")
 *   arrive even with the app closed. Turned on from the Notifications panel.
 * - Opening the app: the page last seen shows at once while a fresh copy is
 *   fetched; the built files (named by their contents) are kept once fetched.
 *   Nothing from /api is ever cached: it's always live.
 */
const CACHE = 'jarvis-v1';

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    for (const name of await caches.keys()) if (name !== CACHE) await caches.delete(name);
    await self.clients.claim();
  })());
});

self.addEventListener('fetch', (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== 'GET' || url.origin !== self.location.origin || url.pathname.startsWith('/api/')) return;

  if (url.pathname.startsWith('/assets/')) {
    // Content-named: a cached copy is always the right one.
    event.respondWith(caches.open(CACHE).then(async (cache) => {
      const hit = await cache.match(request);
      if (hit) return hit;
      const fresh = await fetch(request);
      if (fresh.ok) cache.put(request, fresh.clone());
      return fresh;
    }));
    return;
  }
  if (request.mode === 'navigate') {
    // The last page at once, a fresh one for next time; the network when there's no copy yet.
    event.respondWith(caches.open(CACHE).then(async (cache) => {
      const kept = await cache.match('/');
      const fresh = fetch(request).then((response) => {
        if (response.ok) cache.put('/', response.clone());
        return response;
      }).catch(() => kept);
      return kept || fresh;
    }));
  }
});

self.addEventListener('push', (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (e) { data = { body: event.data ? event.data.text() : '' }; }
  event.waitUntil(self.registration.showNotification(data.title || 'JARVIS', {
    body: data.body || '',
    icon: '/icon-192.png',
    badge: '/icon-192.png',
    data: { url: data.url || '/' },
  }));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || '/';
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const client of windows) if ('focus' in client) return client.focus();
    return self.clients.openWindow(url);
  })());
});
