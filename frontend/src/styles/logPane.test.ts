// @vitest-environment node
/* The log pane's row rules must reach rows inside `.log-block`
   (the wrap/stderr direct-child selectors silently stopped matching), and every `.ansi-fg-*` class must
   stay at or above 4.5:1 against --bg-log in every palette. Reads the real shipped CSS, so a token or
   selector change that breaks either fails here without a browser. */
import { readFileSync } from 'node:fs'
import { expect, test } from 'vitest'
import { LOOKS, colour, contrast } from '../test/palettes'

const read = (name: string) => readFileSync(new URL(name, import.meta.url), 'utf8').replace(/\r\n/g, '\n')
const components = read('./components.css')

test('log rows keep wrapping and the stderr colour inside a block, and wrap-off still wins', () => {
  // Rows live inside `.log-block`; direct-child-only selectors no longer see them.
  expect(components).toMatch(/\.logview \.log-row\s*\{[^}]*white-space:\s*pre-wrap/)
  expect(components).toMatch(/\.logview \.log-row\s*\{[^}]*overflow-wrap:\s*anywhere/)
  expect(components).toMatch(/\.logview \.log-row\[data-stream="stderr"\]\s*\{[^}]*var\(--status-warn-text\)/)
  expect(components).toMatch(/\.logview\.log-nowrap \.log-row\s*\{[^}]*white-space:\s*pre\b/)
  expect(components).not.toMatch(/\.logview \.log-row\s*\{[^}]*white-space:\s*inherit/)
})

const ansiPairs = [...components.matchAll(/\.ansi-fg-(\d+)\s*\{\s*color:\s*var\((--[\w-]+)\);/g)]
  .map((m) => [Number(m[1]), m[2]] as const)

test('all 16 ANSI foreground classes map to a token', () => {
  expect(ansiPairs.map(([n]) => n)).toEqual(Array.from({ length: 16 }, (_, i) => i))
})

test('every ANSI foreground class clears 4.5:1 on --bg-log in every palette', () => {
  expect(ansiPairs).toHaveLength(16)
  for (const look of LOOKS) {
    const bg = colour(look, 'bg-log')
    for (const [n, token] of ansiPairs) {
      const ratio = contrast(colour(look, token.slice(2)), bg)
      expect(ratio, `ansi-fg-${n} (${token}) on ${bg} in ${look.name}`).toBeGreaterThanOrEqual(4.5)
    }
  }
})

// the daemon journal's time prefix and severity tint use tokens too; each must clear 4.5:1 on --bg-log.
test('the journal time prefix and severity tints clear 4.5:1 on --bg-log in every palette', () => {
  const rule = (selector: RegExp) => {
    const m = components.match(selector)
    expect(m, String(selector)).not.toBeNull()
    return m![1]
  }
  const tokens4 = [
    rule(/\.logview \.log-ts\s*\{[^}]*color:\s*var\((--[\w-]+)\)/),
    rule(/\.logview \.log-row:is\(\.log-p0, \.log-p1, \.log-p2, \.log-p3\)\s*\{\s*color:\s*var\((--[\w-]+)\)/),
    rule(/\.logview \.log-row\.log-p4\s*\{\s*color:\s*var\((--[\w-]+)\)/),
  ]
  for (const look of LOOKS) {
    const bg = colour(look, 'bg-log')
    for (const token of tokens4) {
      expect(contrast(colour(look, token.slice(2)), bg), `${token} on ${bg} in ${look.name}`).toBeGreaterThanOrEqual(4.5)
    }
  }
})
