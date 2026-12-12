// Phase 5: the installable shell. The manifest and the service worker are served exactly as the files in
// public/ are (Vite copies the directory verbatim into dist/), so a missing field or icon fails here first.
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, test } from 'vitest'

const frontend = join(import.meta.dirname, '..')
const read = (rel: string) => readFileSync(join(frontend, rel), 'utf8')

type Icon = { src: string; sizes: string; purpose: string }

describe('the PWA shell', () => {
  const manifest = JSON.parse(read('public/manifest.webmanifest')) as {
    name: string; short_name: string; start_url: string; scope: string; display: string
    background_color: string; theme_color: string; icons: Icon[]
  }

  test('the manifest names the app and opens the dashboard standalone', () => {
    expect(manifest.name).toBe('StackHull')
    expect(manifest.short_name).toBe('StackHull')
    expect(manifest.start_url).toBe('/')
    expect(manifest.scope).toBe('/')
    expect(manifest.display).toBe('standalone')
    expect(manifest.background_color).toMatch(/^#[0-9a-f]{6}$/)
    expect(manifest.theme_color).toMatch(/^#[0-9a-f]{6}$/)
    // the splash and the address bar stay the page's dark ground, whatever the icon colour
    expect(manifest.background_color).toBe('#0b0f17')
    expect(manifest.theme_color).toBe('#0b0f17')
  })

  test('the icons Chrome and iOS ask for are real files', () => {
    const sizes = manifest.icons.map((i) => i.sizes)
    expect(sizes).toContain('192x192')
    expect(sizes).toContain('512x512')
    expect(manifest.icons.some((i) => i.purpose.includes('maskable'))).toBe(true)
    for (const icon of manifest.icons) expect(existsSync(join(frontend, 'public', icon.src))).toBe(true)
    expect(existsSync(join(frontend, 'public', 'icon-180.png'))).toBe(true) // the apple-touch-icon
  })

  test('the page links the manifest, the touch icon and both theme colours', () => {
    const html = read('index.html')
    expect(html).toContain('rel="manifest" href="/manifest.webmanifest"')
    expect(html).toContain('rel="apple-touch-icon" href="/icon-180.png"')
    expect(html).toContain('media="(prefers-color-scheme: dark)"')
    expect(html).toContain('media="(prefers-color-scheme: light)"')
  })

  test('the service worker installs but never caches a response', () => {
    const sw = read('public/sw.js')
    expect(sw).toContain("addEventListener('install'")
    expect(sw).toContain("addEventListener('fetch'")
    expect(sw).not.toContain('caches')
    expect(sw).not.toContain('.respondWith(')
  })
})
