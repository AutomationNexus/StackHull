import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, test } from 'vitest'
import { LOOKS, colour, contrast, over } from '../test/palettes'
import { DEFAULT_PALETTE, PALETTES, isPalette } from './palettes'

const read = (rel: string) => readFileSync(join(import.meta.dirname, '..', rel), 'utf8')

test('the list and the stylesheet hold the same palettes, dark and light', () => {
  const css = read('styles/palettes.css')
  const named = (theme: string) => [...css.matchAll(new RegExp(`\\[data-theme="${theme}"\\]\\[data-pal="(\\w+)"\\] \\{`, 'g'))].map((m) => m[1])
  const others = PALETTES.map((p) => p.id).filter((id) => id !== DEFAULT_PALETTE)
  expect(named('dark')).toEqual(others) // the default has no block of its own: it is the fallback
  expect(named('light')).toEqual(others)
})

test('every palette sets the same values, so none keeps a colour of another', () => {
  const [first] = LOOKS.filter((l) => l.palette === 'nebula')
  for (const l of LOOKS.filter((l) => l.palette !== DEFAULT_PALETTE)) expect(l.own, l.name).toEqual(first.own)
})

test('only a known name is a palette', () => {
  expect(isPalette('ember')).toBe(true)
  expect(isPalette('mauve')).toBe(false)
  expect(isPalette(null)).toBe(false)
})

/** The white overlays of the shell and the page band, read from the stylesheets so a stronger one is tested too. */
function whiteOverlays(): string[] {
  const css = read('styles/pages/shell.css') + read('styles/components.css') + read('styles/blocks.css')
  return [...new Set([...css.matchAll(/background:\s*(rgba\(255, 255, 255, 0\.\d+\))/g)].map((m) => m[1]))]
}

describe.each(LOOKS)('$name', (look) => {
  const c = (token: string) => colour(look, token)
  const check = (min: number, pairs: [string, string, string][]) => {
    const low = pairs.map(([what, fg, bg]) => [what, Math.round(contrast(fg, bg) * 100) / 100] as const).filter(([, r]) => r < min)
    expect(low).toEqual([])
  }

  test('text is readable (4.5:1) on the page, on a card and on its tints', () => {
    const grounds = { page: c('bg-page'), card: c('bg-solid'), log: c('bg-log') }
    check(4.5, Object.entries(grounds).flatMap(([on, bg]) => ['fg', 'fg-muted', 'accent-text'].map((t): [string, string, string] => [`${t} on ${on}`, c(t), bg])))
    check(4.5, ['fg', 'fg-muted'].map((t) => [`${t} on a hovered row`, c(t), over(c('glass-2'), c('bg-solid'))]))
    check(4.5, ['ok', 'warn', 'fail', 'info'].flatMap((s): [string, string, string][] => [
      [`${s} text on a card`, c(`status-${s}-text`), c('bg-solid')],
      [`${s} text on its tint`, c(`status-${s}-text`), over(c(`status-${s}-tint`), c('bg-solid'))],
    ]))
    check(4.5, [['accent text on its tint', c('accent-text'), over(c('accent-tint'), c('bg-solid'))]])
  })

  test('text on the main button is readable at both ends', () => {
    check(4.5, [...['b1', 'b2', 'accent-fill'].map((t): [string, string, string] => [t, c('accent-on'), c(t)]),
      ...['n1', 'n2'].map((t): [string, string, string] => [t, c('n0'), c(t)])])
  })

  test('the deck: white text over the whole gradient, also on a hovered control', () => {
    const overlays = whiteOverlays()
    expect(overlays.length).toBeGreaterThan(1)
    check(4.5, ['s1', 's2', 's3'].flatMap((s): [string, string, string][] => [
      [`menu text on ${s}`, 'rgba(255, 255, 255, 0.88)', c(s)],
      ...overlays.map((o): [string, string, string] => [`white on ${o} over ${s}`, '#ffffff', over(o, c(s))]),
    ]))
    // The page band's glow, at its brightest, under text and under a button.
    const glow = /--band: radial-gradient\([^;]*var\(--n2\) (\d+)%, transparent\)/.exec(read('styles/palettes.css'))
    const n2 = c('n2').slice(1).match(/../g)!.map((h) => parseInt(h, 16)).join(', ')
    const lit = ['s2', 's3'].map((s) => over(`rgba(${n2}, ${Number(glow![1]) / 100})`, c(s)))
    check(4.5, lit.flatMap((ground): [string, string, string][] => [
      [`summary on the glow ${ground}`, 'rgba(255, 255, 255, 0.88)', ground],
      ...overlays.map((o): [string, string, string] => [`white on ${o} over the glow ${ground}`, '#ffffff', over(o, ground)]),
    ]))
    check(3, ['s1', 's2', 's3'].map((s) => [`lit glyph on ${s}`, c('n1'), c(s)]))
  })

  test('status dots and borders that carry meaning reach 3:1', () => {
    check(3, ['ok', 'warn', 'fail'].map((s) => [s, c(`status-${s}`), c('bg-solid')]))
  })
})

test('the count on the deck is readable', () => {
  expect(contrast('#ffffff', '#c42f3b')).toBeGreaterThanOrEqual(4.5)
})
