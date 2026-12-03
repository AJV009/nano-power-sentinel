/* Service worker: shell cached under a name that is the content hash of the shell (substituted by the
   server at start-up). Never caches the API. Navigation is network-first with a 1.5 s timeout. */
const CACHE = 'w7900-__V__';
const SHELL = ['./', 'manifest.webmanifest', 'icons/icon-192.png'];
self.addEventListener('install', (e) => { e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL))); });
self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});
const isShell = (url) => /\.(js|css|png|webmanifest)$/.test(url.pathname) || url.pathname.endsWith('/');
function timeout(ms) { return new Promise((_, rej) => setTimeout(() => rej(new Error('slow')), ms)); }
self.addEventListener('fetch', (e) => {
  const req = e.request, url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== location.origin || !isShell(url)) return;
  e.respondWith((async () => {
    const cache = await caches.open(CACHE);
    try {
      const res = await Promise.race([fetch(req), timeout(req.mode === 'navigate' ? 1500 : 8000)]);
      if (res.ok && !res.redirected && !(res.headers.get('content-type') || '').includes('json')) {
        cache.put(req, res.clone());
      }
      return res;
    } catch (err) {
      return (await cache.match(req, { ignoreSearch: true })) || (await cache.match('./')) || Response.error();
    }
  })());
});
