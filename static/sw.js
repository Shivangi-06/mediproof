// MediProof service worker: app shell offline, everything live (API, WebSocket) always from the network.
const CACHE = 'mediproof-v10';
const SHELL = ['/', '/console', '/static/style.css?v=8', '/static/field.js?v=6', '/static/console.js?v=9',
  '/static/pcm-recorder.js', '/static/pcm-player.js', '/static/vendor/jsQR.js',
  '/static/icons/icon-192.png', '/static/icons/icon-512.png', '/manifest.webmanifest'];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.origin !== location.origin || url.pathname.startsWith('/api/') || url.pathname.startsWith('/ws/')) return;
  // network first so a redeploy shows up immediately; cache is the offline fallback
  e.respondWith(fetch(e.request).then((r) => {
    const copy = r.clone();
    caches.open(CACHE).then((c) => c.put(e.request, copy));
    return r;
  }).catch(() => caches.match(e.request, { ignoreSearch: false }).then((r) => r || caches.match('/'))));
});
