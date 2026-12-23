import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, test } from 'vitest'

// jsdom has no layout, so what the top bar does as the window narrows is pinned in the stylesheet source.
// e2e/brand-rail.spec.ts looks at the same things in a browser.
const css = readFileSync(join(import.meta.dirname, 'pages/shell.css'), 'utf8').replace(/\r\n/g, '\n').replace(/\/\*[\s\S]*?\*\//g, '')
const storage = readFileSync(join(import.meta.dirname, '../components/shell/storage.ts'), 'utf8')

/** The body of every `@media (max-width: <width>px)` block together. */
const upTo = (width: number) =>
  [...css.matchAll(new RegExp(`@media \\(max-width: ${width}px\\) \\{([\\s\\S]*?)\\n\\}`, 'g'))].map((m) => m[1]).join('\n')
const narrow = Number(/NARROW_QUERY = '\(max-width: (\d+)px\)'/.exec(storage)?.[1])

test('the menu gives way to the menu button at the width the shell listens to', () => {
  expect(narrow).toBeGreaterThan(0)
  const block = upTo(narrow)
  expect(block).toMatch(/\.deck > \.mainmenu\s*\{\s*display:\s*none/)
  expect(block).toMatch(/\.deck \.menu-button[^{]*\{\s*display:\s*inline-flex/)
  // and only there: on a wide window the button is gone, so no control is left that opens nothing
  expect(css.slice(0, css.indexOf('@media (max-width: 1240px)'))).toMatch(/\.deck \.menu-button[^{]*\{\s*display:\s*none/)
})

test('no width hides the brand; a tight bar clips the name and keeps the mark', () => {
  expect(css).not.toMatch(/\.brand(-mark)?[^{,]*\{[^}]*display:\s*none/)
  for (const width of [1240, 760]) expect(upTo(width), String(width)).toMatch(/\.deck \.brand \.label\s*\{[^}]*clip-path:\s*inset\(50%\)/)
})

test('the mark in the bar keeps a size of its own beside the glyphs', () => {
  expect(css).toMatch(/:is\(\.deck, \.drawer\) \.brand-mark\s*\{[^}]*width:\s*30px/)
  expect(css).toMatch(/\.mainmenu svg\s*\{[^}]*width:\s*20px/)
})

test('the drawer stands at the left edge, over the page, and scrolls when it is taller than the window', () => {
  const drawer = /\ndialog\.drawer\s*\{([^}]*)\}/.exec(css)?.[1] ?? ''
  expect(drawer).toMatch(/inset:\s*0 auto 0 0/)
  expect(drawer).toMatch(/width:\s*min\(300px, 86vw\)/)
  expect(drawer).toMatch(/overflow-y:\s*auto/)
})
