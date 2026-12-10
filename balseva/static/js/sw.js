/* Bal Seva service worker: cache-first static assets, network-first pages with an offline fallback,
   and Web Push notifications. Form POSTs are never cached; offline submissions are queued by offline.js. */
const VERSION = 'balseva-v12';  // static URLs carry ?v=<asset version>, so updated files are new cache entries
const STATIC = VERSION + '-static';
const PAGES = VERSION + '-pages';
const PRECACHE = ['/offline', '/static/css/tokens.css', '/static/css/glass.css', '/static/css/app.css', '/static/vendor/bootstrap-icons/fonts/bootstrap-icons.woff2', '/static/js/app.js', '/static/js/offline.js',
  '/static/vendor/bootstrap/bootstrap.min.css', '/static/vendor/bootstrap/bootstrap.bundle.min.js',
  '/static/vendor/bootstrap-icons/bootstrap-icons.min.css', '/static/vendor/htmx/htmx.min.js',
  '/static/icons/icon-192.png', '/static/fonts/inter-latin-400-normal.woff2', '/static/fonts/inter-latin-600-normal.woff2', '/static/fonts/inter-latin-700-normal.woff2'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(STATIC).then(c => c.addAll(PRECACHE)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => !k.startsWith(VERSION)).map(k => caches.delete(k))))
    // Navigation preload: the page request starts while the worker boots, instead of after (faster page changes).
    .then(() => self.registration.navigationPreload && self.registration.navigationPreload.enable())
    .then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;
  if (url.pathname.startsWith('/static/')) {  // cache-first
    e.respondWith(caches.match(req).then(hit => hit || fetch(req).then(res => {
      const copy = res.clone(); caches.open(STATIC).then(c => c.put(req, copy)); return res;
    })));
    return;
  }
  if (req.mode === 'navigate') {  // network-first, fall back to the last copy, then the offline page
    e.respondWith(Promise.resolve(e.preloadResponse).then(pre => pre || fetch(req)).then(res => {
      if (res.ok && url.pathname.startsWith('/driver')) { const copy = res.clone(); caches.open(PAGES).then(c => c.put(req, copy)); }
      return res;
    }).catch(() => caches.match(req).then(hit => hit || caches.match('/offline'))));
  }
});
self.addEventListener('push', e => {
  let data = {title: 'Bal Seva', body: '', url: '/'};
  try { data = Object.assign(data, e.data.json()); } catch (err) {}
  const opts = {body: data.body, icon: '/static/icons/icon-192.png', badge: '/static/icons/badge-72.png',
    data: {url: data.url}, timestamp: Date.now()};
  if (data.tag) { opts.tag = data.tag; opts.renotify = true; }  // a bundle replaces the previous bundle
  e.waitUntil(Promise.all([
    self.registration.showNotification(data.title, opts),
    // Open pages update their bell and the Notifications page at once (notify.js) instead of at the next poll.
    self.clients.matchAll({type: 'window'}).then(cs => cs.forEach(c => c.postMessage({type: 'notify'})))]));
});
self.addEventListener('notificationclick', e => {
  e.notification.close();
  const target = (e.notification.data && e.notification.data.url) || '/';
  e.waitUntil(clients.matchAll({type: 'window'}).then(list => {
    for (const c of list) { if (c.url.includes(target) && 'focus' in c) return c.focus(); }
    // Reuse an open app window: open the record there (the tap marks the notification read).
    const w = list.find(c => 'navigate' in c && 'focus' in c);
    if (w) return w.focus().then(c => (c || w).navigate(target)).catch(() => clients.openWindow(target));
    return clients.openWindow(target);
  }));
});
self.addEventListener('message', e => { if (e.data === 'flush-queue') self.clients.matchAll().then(cs => cs.forEach(c => c.postMessage('flush-queue'))); });
