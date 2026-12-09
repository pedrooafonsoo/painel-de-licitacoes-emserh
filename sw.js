// sw.js — robusto, v16 (pesquisa de licitações anteriores; dados sempre rede primeiro)
const CACHE_NAME = 'licitacoes-cache-16';

// URLs resolvidas pelo escopo do SW
const INDEX_URL = new URL('./index.html', self.registration.scope).href;
const BEEP_URL  = new URL('./beep.mp3',   self.registration.scope).href;

self.addEventListener('install', event => {
  event.waitUntil(
    caches.open(CACHE_NAME).then(cache =>
      cache.addAll([INDEX_URL, BEEP_URL]).catch(() => Promise.resolve())
    )
  );
  self.skipWaiting();
});

self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    if ('navigationPreload' in self.registration) {
      await self.registration.navigationPreload.enable();
    }
    const names = await caches.keys();
    await Promise.all(names.filter(n => n !== CACHE_NAME).map(n => caches.delete(n)));
  })());
  self.clients.claim();
});

self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);

  // 1) Navegação (SPA)
  if (req.mode === 'navigate') {
    event.respondWith((async () => {
      try {
        const preloaded = 'navigationPreload' in self.registration ? await event.preloadResponse : null;
        const resp = preloaded || await fetch(req);
        
        // CORREÇÃO CRÍTICA: Clonar AQUI, antes de qualquer uso assíncrono
        const respClone = resp.clone();
        event.waitUntil(
          caches.open(CACHE_NAME).then(c => c.put(INDEX_URL, respClone))
        );
        
        return resp;
      } catch {
        const cached = await caches.match(INDEX_URL);
        return cached || new Response('Offline. Reconectando...', {
          status: 503, headers: { 'Content-Type': 'text/plain; charset=utf-8' }
        });
      }
    })());
    return;
  }

  // 2) Dados (arquivo gerado pelo coletor ou a planilha antiga): sempre rede primeiro
  const ehDados = url.hostname.includes('opensheet.elk.sh')
    || url.hostname.includes('raw.githubusercontent.com')
    || url.pathname.includes('/dados/');
  if (ehDados) {
    const cacheKey = url.origin + url.pathname;
    event.respondWith((async () => {
      const cache = await caches.open(CACHE_NAME);
      const cached = await cache.match(cacheKey);
      try {
        const resp = await fetch(req);
        if (resp && resp.ok) {
            // CORREÇÃO CRÍTICA: Clonar imediatamente
            const respClone = resp.clone();
            event.waitUntil(cache.put(cacheKey, respClone));
        }
        return resp;
      } catch {
        // Offline: retorna o último JSON salvo ou array vazio
        return cached || new Response(JSON.stringify([]), {
          status: 200, headers: { 'Content-Type': 'application/json; charset=utf-8' }
        });
      }
    })());
    return;
  }

  // 3) Mesma origem (Static assets)
  if (url.origin === self.location.origin) {
    event.respondWith((async () => {
      // Tenta cache primeiro
      const cached = await caches.match(req);
      if (cached) return cached;

      // Se não tem no cache, busca na rede
      const resp = await fetch(req);
      
      // Se for o index.html ou raiz, atualiza o cache em background
      if (resp && resp.ok && (url.pathname.endsWith('/index.html') || url.pathname === '/')) {
        const respClone = resp.clone();
        event.waitUntil(
            caches.open(CACHE_NAME).then(c => c.put(INDEX_URL, respClone))
        );
      }
      
      return resp;
    })());
    return;
  }
});