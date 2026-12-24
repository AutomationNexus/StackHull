// public/theme.js sets the look before the app runs. It cannot import anything, so this holds it to storage.ts.
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { STORAGE } from '../../lib/naming'
import { deviceTheme, readCalm, readMode, readPalette } from './storage'

const frontend = join(import.meta.dirname, '../../..')
const script = readFileSync(join(frontend, 'public/theme.js'), 'utf8')
const root = document.documentElement
// The file is a plain script for the page; running its text here is the point of the test.
const run = () => { new Function(script)() }
const look = () => ({ theme: root.dataset.theme, pal: root.dataset.pal, calm: root.classList.contains('calm') })

beforeEach(() => localStorage.clear())
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  delete root.dataset.theme
  delete root.dataset.pal
  root.classList.remove('calm')
})

test('the page loads it first, as a file: the content security policy allows no inline script', () => {
  const html = readFileSync(join(frontend, 'index.html'), 'utf8')
  const tag = html.indexOf('<script src="/theme.js"></script>')
  expect(tag).toBeGreaterThan(-1)
  expect(tag).toBeLessThan(html.indexOf('type="module"'))
  expect(tag).toBeLessThan(html.indexOf('</head>'))
  expect(html).not.toMatch(/<script(?![^>]*\bsrc=)/)
})

test.each([
  [null, null, null], ['light', 'ember', 'calm'], ['dark', 'nebula', 'full'], ['device', 'graphite', null], ['odd', 'skyway', 'odd'],
])('stored %s / %s / %s gives what the app reads', (mode, palette, motion) => {
  vi.stubGlobal('matchMedia', vi.fn(() => ({ matches: true }))) // the device is light
  if (mode) localStorage.setItem(STORAGE.theme, mode)
  if (palette) localStorage.setItem(STORAGE.palette, palette)
  if (motion) localStorage.setItem(STORAGE.motion, motion)
  run()
  const stored = readMode()
  expect(look()).toEqual({ theme: stored === 'device' ? deviceTheme() : stored, pal: readPalette(), calm: readCalm() })
})

test('a blocked storage gives the defaults', () => {
  vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('blocked') })
  run()
  expect(look()).toEqual({ theme: 'dark', pal: 'skyway', calm: false })
})
