// Walailak Channel Play – service worker: ติดตั้งเป็นแอป และเปิดได้แม้เน็ตช้า/หลุด
const SHELL = 'wuplay-shell-v3';
const DATA = 'wuplay-data-v1';
const SHELL_FILES = ['./', './index.html', './manifest.webmanifest', './icon-192.png', './icon-512.png'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(SHELL).then(c => c.addAll(SHELL_FILES)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => ![SHELL, DATA].includes(k)).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET') return;
  // หน้าแอปและข้อมูลรายการ: เอาของใหม่ก่อน ถ้าเน็ตไม่มีใช้ของที่เก็บไว้
  // รายการคลิป (app.json): แสดงของที่เก็บไว้ทันที แล้วโหลดของใหม่เบื้องหลัง ถ้าเปลี่ยนจะบอกหน้าแอปให้อัปเดต
  if (url.origin === location.origin && /\/app\.json$/.test(url.pathname)) {
    e.respondWith(caches.open(DATA).then(async c => {
      const hit = await c.match(e.request, { ignoreSearch: true });
      const oldP = hit ? hit.clone().text() : Promise.resolve(null);  // อ่านก่อนส่งให้หน้าแอป (body ใช้ได้ครั้งเดียว)
      const net = fetch(e.request.url, { cache: 'no-cache' }).then(async r => {
        if (r.ok) {
          const fresh = r.clone(), old = await oldP, txt = await fresh.clone().text();
          await c.put(e.request, fresh);
          if (hit && old !== txt) (await self.clients.matchAll()).forEach(cl => cl.postMessage({ type: 'data-updated' }));
        }
        return r;
      }).catch(() => hit);
      if (hit) { e.waitUntil(net); return hit; }
      return net;
    }));
    return;
  }
  if (url.origin === location.origin) {
    e.respondWith(fetch(e.request).then(r => {
      if (r.ok) { const copy = r.clone(); caches.open(/\.json$/.test(url.pathname) ? DATA : SHELL).then(c => c.put(e.request, copy)); }
      return r;
    }).catch(() => caches.match(e.request, { ignoreSearch: true }).then(r => r || caches.match('./index.html'))));
    return;
  }
  // ภาพปกจาก YouTube: เก็บไว้ใช้ซ้ำ
  if (url.hostname === 'i.ytimg.com') {
    e.respondWith(caches.open('wuplay-thumbs-v1').then(c => c.match(e.request).then(hit => hit || fetch(e.request).then(r => { if (r.ok || r.type === 'opaque') c.put(e.request, r.clone()); return r; }))));
  }
});
