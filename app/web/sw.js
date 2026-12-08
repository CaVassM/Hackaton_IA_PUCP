// Guarda la app para abrirla sin señal; el último pronóstico se guarda aparte (localStorage).
const C = "checaya-v8", TEJAS = "checaya-tejas";
const SHELL = ["./", "app.css", "app.js", "operacion.js", "icon.svg", "icono.svg", "logo.svg", "logo-claro.svg", "manifest.webmanifest", "fonts/bricolage-latin-wght.woff2",
  "fonts/atkinson-hyperlegible-latin-400-normal.woff2", "fonts/atkinson-hyperlegible-latin-700-normal.woff2",
  "vendor/leaflet/leaflet.css", "vendor/leaflet/leaflet.js"];
self.addEventListener("install", e => e.waitUntil(caches.open(C).then(c => c.addAll(SHELL)).then(() => self.skipWaiting())));
self.addEventListener("activate", e => e.waitUntil(caches.keys().then(k => Promise.all(k.filter(x => x !== C && x !== TEJAS).map(x => caches.delete(x)))).then(() => self.clients.claim())));
self.addEventListener("fetch", e => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.pathname.includes("/api/")) return;
  if (u.hostname.endsWith("arcgisonline.com")) {         // imágenes satelitales: se guardan para verlas sin señal
    e.respondWith(caches.open(TEJAS).then(c => c.match(e.request).then(r => r || fetch(e.request).then(n => { c.put(e.request, n.clone()); return n; }))));
    return;
  }
  e.respondWith(fetch(e.request).then(r => { const k = r.clone(); caches.open(C).then(c => c.put(e.request, k)); return r; })
    .catch(() => caches.match(e.request, { ignoreSearch: true })));
});
