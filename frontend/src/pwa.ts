/** The PWA service worker: registered in a production build only (in dev it would shadow HMR, in tests
    jsdom has none). A refused registration changes nothing: the dashboard works without it. */
export function registerServiceWorker(): void {
  if (!import.meta.env.PROD || !('serviceWorker' in navigator)) return
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => {})
  })
}
