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

test('the rail clips the label visually instead of removing it, and stacks the mark over the toggle', () => {
  const components = railBlocks(read('./components.css')).join('\n')
  expect(components).toMatch(/\.sidenav \.label[^{]*\{[^}]*clip-path:\s*inset\(50%\)/)
  expect(components).not.toMatch(/\.sidenav \.label[^{]*\{[^}]*display:\s*none/)
  const shell = railBlocks(read('./pages/shell.css')).join('\n')
  expect(shell).toMatch(/\.sidenav-head\s*\{[^}]*flex-direction:\s*column/)
})
