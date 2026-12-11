// ChessLab service worker: makes the site installable, lets it open without a network and shows
// notifications (see the end of the file).
// Static files come from the network first (so an update shows up at once) and from the
// cache only when the server cannot be reached; the API and the socket are never cached.
const CACHE = 'chesslab-v3';
const SHELL = ['/', '/static/css/app.css', '/static/js/app.js', '/static/fonts/nunito.woff2',
  '/static/icons/icon-192.png', '/manifest.webmanifest'];

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== 'GET' || url.origin !== location.origin) return;
  if (url.pathname.startsWith('/api/') || url.pathname === '/ws') return;
  if (!(url.pathname === '/' || url.pathname.startsWith('/static/') || url.pathname === '/manifest.webmanifest')) return;
  event.respondWith(caches.open(CACHE).then(async (cache) => {
    try {
      const res = await fetch(event.request);
      if (res.ok) cache.put(event.request, res.clone());
      return res;
    } catch (err) {
      const cached = await cache.match(event.request);
      if (cached) return cached;
      throw err;
    }
  }));
});

// Notifications (Web Push). Pushes carry no data: the server only knocks, and the worker asks it what
// happened (with the session cookie) and shows that. A push must always show something, or browsers
// stop delivering them, so when the server cannot be asked a short generic notice is shown instead.
const ICON = '/static/icons/icon-192.png';
const GENERIC = { ru: 'Новое событие в ChessLab', en: 'Something new in ChessLab', sr: 'Nešto novo u ChessLab-u' };
const ASK_TIMEOUT = 8000;

async function askServer() {
  const sub = await self.registration.pushManager.getSubscription();
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), ASK_TIMEOUT);
  try {
    const res = await fetch('/api/push/pending', {
      method: 'POST', credentials: 'same-origin', signal: abort.signal, headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ endpoint: sub ? sub.endpoint : null }),
    });
    if (!res.ok) return null;
    return await res.json();
  } finally {
    clearTimeout(timer);
  }
}

async function showPushed() {
  let data = null;
  try { data = await askServer(); } catch { /* offline, or the server is restarting */ }
  const items = (data && Array.isArray(data.items)) ? data.items : [];
  if (!items.length) {
    if (data) {   // nothing waits any more (they opened the site meanwhile): quiet if a window shows it
      const wins = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
      if (wins.some((w) => w.visibilityState === 'visible')) return;
    }
    const lang = String((self.navigator && self.navigator.language) || 'ru').slice(0, 2);
    await self.registration.showNotification('ChessLab', {
      body: GENERIC[lang] || GENERIC.ru, tag: 'chesslab', icon: ICON, badge: ICON, data: { url: '/' } });
    return;
  }
  await Promise.all(items.map((it) => self.registration.showNotification(String(it.title), {
    body: String(it.body || ''), tag: String(it.tag || 'chesslab'), renotify: data.fresh !== false,
    icon: ICON, badge: ICON, timestamp: Number(it.ts) || Date.now(), data: { url: it.url } })));
}

self.addEventListener('push', (event) => {
  event.waitUntil(showPushed());
});

// A tap opens the game or the challenges: in a window that is already open if there is one.
self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const wanted = event.notification.data && event.notification.data.url;
  const url = typeof wanted === 'string' && wanted.startsWith('/#/') ? wanted : '/';
  event.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const win = wins.find((w) => new URL(w.url).origin === self.location.origin);
    if (win) {
      try { await win.focus(); } catch { /* not allowed: the message still moves it */ }
      win.postMessage({ t: 'open', url });
      return;
    }
    await self.clients.openWindow(url);
  })());
});

// The browser replaced the subscription (Firefox does this now and then): tell the server the new one.
self.addEventListener('pushsubscriptionchange', (event) => {
  event.waitUntil((async () => {
    const old = event.oldSubscription;
    const sub = event.newSubscription
      || (old && await self.registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: old.options.applicationServerKey }));
    if (!sub) return;
    await fetch('/api/push/subscription', {
      method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ endpoint: sub.endpoint, replaces: old ? old.endpoint : null }),
    });
  })());
});
