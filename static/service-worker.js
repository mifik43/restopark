const CACHE_NAME = 'restopark-static-v2';
// Only known, public, non-personal assets may be cached. HTML contains session
// CSRF tokens, so every navigation (including menu and games) is network-only.
const publicAssets = [
    '/static/css/style.css',
    '/static/images/logo.png',
    '/static/images/icon-192.png',
    '/static/images/icon-512.png'
];
self.addEventListener('install', event => {
    event.waitUntil(caches.open(CACHE_NAME)
        .then(cache => Promise.allSettled(publicAssets.map(path => cache.add(path))))
        .then(() => self.skipWaiting()));
});
self.addEventListener('activate', event => {
    event.waitUntil(caches.keys().then(keys => Promise.all(keys
        .filter(name => name.startsWith('restopark-') && name !== CACHE_NAME)
        .map(name => caches.delete(name))))
        .then(() => self.clients.claim()));
});
self.addEventListener('fetch', event => {
    const req = event.request;
    const url = new URL(req.url);
    if (req.method !== 'GET' || req.mode === 'navigate' ||
        url.origin !== self.location.origin || !publicAssets.includes(url.pathname) || url.search) return;
    event.respondWith(fetch(req).catch(async () => {
        const cache = await caches.open(CACHE_NAME);
        return (await cache.match(req)) || Response.error();
    }));
});
