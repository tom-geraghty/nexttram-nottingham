// NextTram offline support. build.py stamps VERSION on every build, so a new
// build installs a fresh cache and removes the old one.
const VERSION = 'nexttram-__VERSION__';
const CORE = ['./', 'data/stops.json', 'data/meta.json'];

self.addEventListener('install', event => {
  event.waitUntil(caches.open(VERSION).then(cache => cache.addAll(CORE)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', event => {
  event.waitUntil(caches.keys()
    .then(keys => Promise.all(keys.filter(k => k.startsWith('nexttram-') && k !== VERSION).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

// Cache first, then refresh the cached copy in the background. Only successful
// same-site responses are kept, so a missing day file is never cached.
self.addEventListener('fetch', event => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== 'GET' || url.origin !== self.location.origin) return;
  const key = request.mode === 'navigate' ? './' : request;
  event.respondWith(caches.open(VERSION).then(async cache => {
    const cached = await cache.match(key, {ignoreSearch: true});
    const fresh = fetch(request).then(response => {
      if (response.ok) cache.put(key, response.clone());
      return response;
    });
    if (cached) {
      event.waitUntil(fresh.catch(() => {}));
      return cached;
    }
    return fresh;
  }));
});
