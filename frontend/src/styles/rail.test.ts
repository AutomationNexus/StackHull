import { readFileSync } from 'node:fs'
import { expect, test } from 'vitest'

// jsdom has no layout, so the rail's look is pinned in the stylesheet source: the container query that makes the
// 56 px rail keeps the brand mark and only clips its label.
const read = (name: string) => readFileSync(new URL(name, import.meta.url), 'utf8').replace(/\r\n/g, '\n')

/** The body of the first `@container (max-width: 120px)` block in a stylesheet. */
function railBlocks(css: string): string[] {
  const out: string[] = []
  const re = /@container \(max-width: 120px\) \{([\s\S]*?)\n\}/g
  for (let m = re.exec(css); m; m = re.exec(css)) out.push(m[1])
  return out
}

test('the rail never hides the brand with display none', () => {
  const blocks = [...railBlocks(read('./components.css')), ...railBlocks(read('./pages/shell.css'))]
  expect(blocks.length).toBeGreaterThanOrEqual(2)
  for (const b of blocks) {
    expect(b).not.toMatch(/\.brand[^{]*\{[^}]*display:\s*none/)
    expect(b).not.toMatch(/\.sidenav-head[^{]*\{[^}]*display:\s*none/)
  }
})

/**
 * The `--nav-w` the app layout ends up with at a ≤1024 px viewport. jsdom has no cascade, so collect every rule
 * that sets it, keep the ones matching the nav state, and let the most specific, then the last, win — which is
 * what the browser does. The page column keeps the rail track in both states; an expanded sidebar is an overlay.
 */
function winningNavWidth(css: string, state: 'rail' | 'full'): string | undefined {
  const source = css.replace(/\/\*[\s\S]*?\*\//g, '')
  const rules: { selector: string; specificity: number; order: number; value: string }[] = []
  let narrow = 0
  let start = 0
  for (let i = 0; i < source.length; i++) {
    if (source[i] === '}') {
      if (narrow > 0) narrow--
      start = i + 1
      continue
    }
    if (source[i] !== '{') continue
    const selector = source.slice(start, i).trim()
    if (selector.startsWith('@media')) {
      if (/\(max-width:\s*1024px\)/.test(selector)) narrow++
      start = i + 1
      continue
    }
    const close = source.indexOf('}', i)
    const value = /(?:^|[;\s])--nav-w\s*:\s*([^;]+)/.exec(source.slice(i + 1, close))?.[1].trim()
    if (value && /^\.app(\[|$)/.test(selector)) {
      // Every rule here applies at a narrow viewport; the media query only narrows *when*, not *whether*.
      const attrs = [...selector.matchAll(/\[data-nav="([^"]+)"\]/g)].map((m) => m[1])
      if (attrs.every((a) => a === state)) {
        const specificity = (selector.match(/\.[\w-]+|\[[^\]]+\]/g) ?? []).length
        rules.push({ selector, specificity, order: rules.length, value })
      }
    }
    i = close
    start = close + 1
  }
  rules.sort((a, b) => a.specificity - b.specificity || a.order - b.order)
  return rules.at(-1)?.value
}

test('the 16 px glyph rule leaves the brand mark at its own 20 px', () => {
  const css = read('./components.css')
  expect(css).toMatch(/\.sidenav svg:not\(\.brand-mark\)[^{]*\{[^}]*width:\s*16px/)
  expect(css).toMatch(/\.brand-mark\s*\{[^}]*width:\s*20px/)
})

test('below 1024 px the expanded sidebar is an overlay drawer and the page keeps the rail track', () => {
  const css = read('./components.css')
  expect(winningNavWidth(css, 'rail')).toBe('var(--rail-w)')
  expect(winningNavWidth(css, 'full')).toBe('var(--rail-w)')
  expect(css).toMatch(/@media \(max-width: 1024px\) \{[\s\S]*?\.app\[data-nav="full"\] \.sidenav \{[^}]*position:\s*fixed[^}]*width:\s*var\(--sidebar-w\)/)
})

test('the rail clips the label visually instead of removing it, and stacks the mark over the toggle', () => {
  const components = railBlocks(read('./components.css')).join('\n')
  expect(components).toMatch(/\.sidenav \.label[^{]*\{[^}]*clip-path:\s*inset\(50%\)/)
  expect(components).not.toMatch(/\.sidenav \.label[^{]*\{[^}]*display:\s*none/)
  const shell = railBlocks(read('./pages/shell.css')).join('\n')
  expect(shell).toMatch(/\.sidenav-head\s*\{[^}]*flex-direction:\s*column/)
})
