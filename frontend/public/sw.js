/* The installable shell (Phase 5). Nothing is cached on purpose: this panel shows live host
   state and mutating actions, so a cached page could serve a stale dashboard or an old bundle
   after an upgrade. The fetch listener is what the install criteria expect; it never calls
   respondWith, so every request goes to the network untouched. */
self.addEventListener('install', () => { self.skipWaiting() })
self.addEventListener('activate', (event) => { event.waitUntil(self.clients.claim()) })
self.addEventListener('fetch', () => {})
