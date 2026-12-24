// Build chunk check (WP-334, audit UI-10). Run after `npm run build`; reads dist/ and fails, with the reason, when
//   (1) no JS chunk contains `xterm`: the terminal was dropped, renamed or inlined past recognition;
//   (2) a chunk that index.html loads at start-up (the entry script and its modulepreload links) contains
//       `xterm`: the terminal is back in the first load instead of behind the Shell tab (AppDetail's lazy import);
//   (3) more than one chunk contains `xterm`: the terminal got duplicated across chunks;
//   (4) the first-load JS is over the budget below: the route-level lazy imports in App.tsx were undone.
// `npm run build` ends with this script, so the shared CI "Build SPA" step, the e2e build and the wheel's build hook
// all enforce it. `--dist <dir>` and `--max-first-load-bytes <n>` exist so the vitest test (src/build-chunks.test.ts)
// can point the script at a fixture. Node stdlib only; no dependency.
import { existsSync, readFileSync, readdirSync, realpathSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { gzipSync } from 'node:zlib'

/**
 * Raw bytes of the JS that index.html loads at start-up. Measured before WP-334 (every page in the entry chunk,
 * no modulepreload): 586,920 B. Measured after: 271,001 B, the entry chunk (260,114 B: Login, the router, the
 * shell and the shared UI) plus the shared Button chunk it preloads (10,887 B). The budget is the after value
 * + 10 %, rounded up. Raise it deliberately, in a PR that says why the first load grew.
 *
 * Raised once, for React 19.3 (react-dom 19.2.7 -> 19.3.1): the first load went from 275,897 B to 305,376 B with
 * no app module added to it. By sourcemap attribution react-dom alone grew 28,419 B (177,993 -> 206,412 B) and
 * react-router + react another 1,183 B; the bundler also folded the Button chunk into the entry chunk (same
 * modules). The budget is again that measurement + 10 %, rounded up.
 *
 * Raised a second time, for the data router (createBrowserRouter in src/main.tsx): only a data router can hold a
 * navigation back, which is how a page asks before unsaved edits are lost. The same sources measured 315,503 B with
 * BrowserRouter and 375,235 B with it: react-router's data router and its helpers, no page. The top bar, the settings
 * menu and the Colours dialog are on every page too and add 9,677 B (384,912 B). The budget is that measurement
 * + 10 %, rounded up.
 */
export const FIRST_LOAD_BUDGET_BYTES = 424_000

const kb = (n) => `${(n / 1000).toFixed(2)} kB`

/** The scripts index.html loads before any route is visited: the module entry plus its modulepreload links. */
function firstLoad(html) {
  const names = new Set()
  for (const tag of html.match(/<(?:script|link)\b[^>]*>/gi) ?? []) {
    const isScript = /^<script\b/i.test(tag) && /\btype=["']module["']/i.test(tag)
    const isPreload = /^<link\b/i.test(tag) && /\brel=["']modulepreload["']/i.test(tag)
    if (!isScript && !isPreload) continue
    const url = /\b(?:src|href)=["']([^"']+)["']/i.exec(tag)?.[1]
    if (url?.endsWith('.js')) names.add(url.split('/').pop())
  }
  return [...names]
}

/** Returns { problems, report }: `problems` is empty when the build is as WP-334 left it. */
export function checkChunks(dist, maxFirstLoadBytes = FIRST_LOAD_BUDGET_BYTES) {
  const problems = []
  const report = []
  const index = join(dist, 'index.html')
  const assets = join(dist, 'assets')
  if (!existsSync(index) || !existsSync(assets)) {
    return { problems: [`${dist} has no index.html and assets/: run \`npm run build\` first`], report }
  }
  const chunks = readdirSync(assets).filter((n) => n.endsWith('.js')).sort()
  const text = new Map(chunks.map((n) => [n, readFileSync(join(assets, n), 'utf8')]))
  const entry = firstLoad(readFileSync(index, 'utf8'))
  if (!entry.length) problems.push('index.html loads no module script: cannot tell which chunk is the entry')
  for (const n of entry) if (!text.has(n)) problems.push(`index.html loads assets/${n}, which is not in ${assets}`)

  const withXterm = chunks.filter((n) => text.get(n).includes('xterm'))
  report.push(`${chunks.length} JS chunk(s); xterm is in: ${withXterm.join(', ') || 'none'}`)
  if (!withXterm.length) problems.push('no JS chunk contains xterm: the Shell tab\'s terminal has gone missing from the build')
  if (withXterm.length > 1) {
    problems.push(`xterm is in ${withXterm.length} chunks (${withXterm.join(', ')}): it must be in exactly one, the Shell tab's`)
  }
  for (const n of entry.filter((e) => withXterm.includes(e))) {
    problems.push(`the entry chunk assets/${n} contains xterm: the terminal must load only when the Shell tab opens`)
  }

  let total = 0
  for (const n of entry.filter((e) => text.has(e))) {
    const bytes = Buffer.byteLength(text.get(n))
    total += bytes
    report.push(`first load: assets/${n} ${bytes} B (${kb(bytes)}), gzip ${kb(gzipSync(text.get(n)).length)}`)
  }
  if (total > maxFirstLoadBytes) {
    problems.push(`the first-load JS is ${total} B, over the ${maxFirstLoadBytes} B budget: a page import went back into the entry chunk`)
  }
  return { problems, report }
}

function main() {
  const arg = (flag) => {
    const i = process.argv.indexOf(flag)
    return i > 0 ? process.argv[i + 1] : undefined
  }
  const dist = resolve(arg('--dist') ?? join(dirname(fileURLToPath(import.meta.url)), '..', 'dist'))
  let budget = FIRST_LOAD_BUDGET_BYTES
  if (process.argv.includes('--max-first-load-bytes')) {
    const given = arg('--max-first-load-bytes') ?? ''
    budget = Number(given)
    // Number('') is 0 and Number('abc') is NaN: neither is a budget, and NaN would make every comparison pass.
    if (given.trim() === '' || !Number.isFinite(budget) || budget < 0) {
      console.error(`check-chunks: --max-first-load-bytes needs a non-negative number of bytes, got "${given}"`)
      process.exit(1)
    }
  }
  const { problems, report } = checkChunks(dist, budget)
  for (const line of report) console.log(`check-chunks: ${line}`)
  if (problems.length) {
    for (const p of problems) console.error(`check-chunks: ${p}`)
    console.error(`check-chunks: FAIL (${problems.length} problem(s))`)
    process.exit(1)
  }
  console.log(`check-chunks: OK (first-load budget ${budget} B)`)
}

// realpath on both sides: a symlinked checkout or a drive-letter case difference must not turn the CLI into a no-op.
const isMain = () => {
  if (!process.argv[1]) return false
  try {
    return realpathSync(fileURLToPath(import.meta.url)) === realpathSync(resolve(process.argv[1]))
  } catch {
    return false
  }
}
if (isMain()) main()
