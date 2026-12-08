import '@testing-library/jest-dom'

// Node 25+ puts its own localStorage/sessionStorage on globalThis. Without --localstorage-file they are
// undefined, and they hide jsdom's, so every test that touches storage fails on a newer local Node while
// CI (Node 22) passes. Put jsdom's storage back so the suite behaves the same on every Node version.
const dom = (globalThis as { jsdom?: { window: Window } }).jsdom
for (const key of ['localStorage', 'sessionStorage'] as const) {
  if (dom && globalThis[key] == null) {
    Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true, writable: true })
  }
}
