// The mark in every place a person sees it: one drawing, kept equal across the inline component, the file icons,
// the docs logo and the stand-in page; opaque PNG icons; an ICO for browsers without SVG tab icons; and the
// contrast of the mark against the surfaces it is drawn on, from the same token files the panel uses.
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, test } from 'vitest'
import { decodePng } from './test/png'

const frontend = join(import.meta.dirname, '..')
const repo = join(frontend, '..')
const front = (rel: string) => readFileSync(join(frontend, rel), 'utf8')
const root = (rel: string) => readFileSync(join(repo, rel), 'utf8')

const TEAL = '#157a8e'
const TEAL_RGB = [0x15, 0x7a, 0x8e]
const GLYPH_DARK = '#5fc4d6'

// --- colour maths (WCAG 2.1 relative luminance) ---------------------------------------------------------------
const rgb = (hex: string) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16))
function luminance(hex: string): number {
  const [r, g, b] = rgb(hex).map((v) => {
    const c = v / 255
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}
function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

/** The `--name: #rrggbb` values of one block of the shared token file. */
function tokenBlock(open: RegExp): Record<string, string> {
  const block = open.exec(front('src/styles/tokens.shared.css'))
  if (!block) throw new Error(`no token block for ${open}`)
  return Object.fromEntries([...block[1].matchAll(/--([a-z0-9-]+):\s*(#[0-9a-fA-F]{6})\b/g)].map((m) => [m[1], m[2]]))
}
const DARK = tokenBlock(/:root,\s*\[data-theme="dark"\]\s*\{([^}]*)\}/)
const LIGHT = tokenBlock(/\[data-theme="light"\]\s*\{([^}]*)\}/)

// --- the drawing, as path data ---------------------------------------------------------------------------------
/** `d` strings split out of string pieces: a path ends at the piece that ends with Z. */
function joinPaths(pieces: string[]): string[] {
  const out: string[] = []
  let cur = ''
  for (const piece of pieces) {
    cur += piece
    if (piece.endsWith('Z')) { out.push(cur); cur = '' }
  }
  return out
}
const svgPaths = (svg: string) => [...svg.matchAll(/<path d="([^"]+)"/g)].map((m) => m[1])

function brandShapes() {
  const src = front('src/components/Brand.tsx')
  const one = (name: string) => new RegExp(`const ${name} = '([^']+)'`).exec(src)![1]
  const chevrons = /const CHEVRONS = \[([\s\S]*?)\n\]/.exec(src)![1]
  return { slab: one('SLAB'), slot: one('SLOT'), chevrons: [...chevrons.matchAll(/'([^']+)'/g)].map((m) => m[1]) }
}

function scriptShapes() {
  const src = front('scripts/make-icons.py')
  const pieces = (name: string) => {
    const body = new RegExp(`^${name} = \\(?([\\s\\S]*?)^(?:\\)|(?=[A-Z]))`, 'm').exec(src)![1]
    return [...body.matchAll(/"([^"]+)"/g)].map((m) => m[1])
  }
  return { slab: joinPaths(pieces('SLAB'))[0], slot: joinPaths(pieces('SLOT'))[0], chevrons: joinPaths(pieces('CHEVRONS')) }
}

describe('one drawing everywhere', () => {
  const brand = brandShapes()

  test('the shapes were found, so the comparisons below compare something', () => {
    expect(brand.slab).toMatch(/^M16\.714 2\.387L.*Z$/)
    expect(brand.slot).toMatch(/^M12\.75 7\.75A.*Z$/)
    expect(brand.chevrons).toHaveLength(2)
  })

  test('the favicon is the small form: the slab without its slot, over the two chevrons', () => {
    expect(svgPaths(front('public/favicon.svg'))).toEqual([brand.slab, ...brand.chevrons])
  })

  test('the docs logo is the full mark, with the slot', () => {
    expect(svgPaths(root('docs/assets/logo.svg'))).toEqual([brand.slab + brand.slot, ...brand.chevrons])
  })

  test('the icon generator draws the same shapes', () => {
    expect(scriptShapes()).toEqual(brand)
  })

  test('the docs favicon is byte for byte the panel favicon', () => {
    expect(root('docs/assets/favicon.svg')).toBe(front('public/favicon.svg'))
  })

  test('the favicon follows the colour scheme and names the product', () => {
    const svg = front('public/favicon.svg')
    expect(svg).toContain(`.i{fill:${TEAL}}`)
    expect(svg).toMatch(new RegExp(`prefers-color-scheme:dark\\)\\{\\.i\\{fill:${GLYPH_DARK}\\}`))
    expect(svg).toContain('aria-label="StackHull"')
  })
})

describe('icon links', () => {
  test('the panel page links the ICO first, then the SVG, then the touch icon and the manifest', () => {
    const html = front('index.html')
    // The ICO names a fixed size, never `any`: Chromium prefers an `any` icon over the SVG and would lose the
    // SVG's dark-scheme colours.
    const ico = html.indexOf('<link rel="icon" href="/favicon.ico" sizes="32x32"')
    const svg = html.indexOf('<link rel="icon" type="image/svg+xml" href="/favicon.svg"')
    expect(ico).toBeGreaterThan(-1)
    expect(svg).toBeGreaterThan(ico)
    expect(html).not.toMatch(/favicon\.ico"[^>]*sizes="any"/)
    expect(html).toContain('rel="apple-touch-icon" href="/icon-180.png"')
    expect(html).toContain('rel="manifest" href="/manifest.webmanifest"')
  })

  test('the panel page and the docs site spell the product StackHull', () => {
    expect(front('index.html')).toMatch(/<title>StackHull Dashboard<\/title>/)
    expect(root('mkdocs.yml')).toMatch(/^site_name: StackHull$/m)
    expect(root('README.md')).toMatch(/^# StackHull$/m)
  })

  test('the stand-in page shown without a panel build carries an icon of its own, inline', () => {
    const html = root('src/stackhull/web/static/index.html')
    const link = /<link rel="icon" type="image\/svg\+xml" href="(data:image\/svg\+xml,[^"]+)"/.exec(html)
    expect(link, 'the stand-in page has no inline icon link').not.toBeNull()
    // The page has no assets beside it, so the icon is the small mark inlined; it must be the favicon's drawing.
    const svg = decodeURIComponent(link![1].slice('data:image/svg+xml,'.length))
    expect(svgPaths(svg)).toEqual(svgPaths(front('public/favicon.svg')))
    expect(svg).toContain(`fill:${TEAL}`)
    expect(svg).toContain(`fill:${GLYPH_DARK}`)
  })

  test('the docs use the white header logo and the equal favicon copy', () => {
    const cfg = root('mkdocs.yml')
    expect(cfg).toMatch(/^ {2}logo: assets\/logo\.svg$/m)
    expect(cfg).toMatch(/^ {2}favicon: assets\/favicon\.svg$/m)
    expect(existsSync(join(repo, 'docs/assets/logo.svg'))).toBe(true)
    expect(root('docs/assets/logo.svg')).toContain('fill="#ffffff"')
  })
})

describe('the icon files', () => {
  type Icon = { src: string; sizes: string; type: string; purpose: string }
  const manifest = JSON.parse(front('public/manifest.webmanifest')) as { icons: Icon[] }
  const pngs = manifest.icons.filter((i) => i.type === 'image/png')

  test('every PNG icon is opaque, the corners included, and as large as the manifest says', () => {
    expect(pngs.map((i) => i.purpose).filter((p) => p === 'any')).toHaveLength(2)
    for (const icon of [...pngs, { src: '/icon-180.png', sizes: '180x180' }]) {
      const img = decodePng(readFileSync(join(frontend, 'public', icon.src)))
      expect(`${img.width}x${img.height}`, icon.src).toBe(icon.sizes)
      for (const [x, y] of [[0, 0], [img.width - 1, 0], [0, img.height - 1], [img.width - 1, img.height - 1]]) {
        expect(img.at(x, y), `${icon.src} corner ${x},${y}`).toEqual([...TEAL_RGB, 255])
      }
      let transparent = 0
      for (let i = 3; i < img.rgba.length; i += 4) if (img.rgba[i] !== 255) transparent++
      expect(transparent, `${icon.src}: transparent pixels`).toBe(0)
    }
  })

  test('the maskable icon keeps its glyph inside the 40 % safe circle', () => {
    const img = decodePng(readFileSync(join(frontend, 'public/icon-maskable-512.png')))
    const c = img.width / 2
    let glyph = 0
    for (let y = 0; y < img.height; y++) {
      for (let x = 0; x < img.width; x++) {
        const [r, g, b] = img.at(x, y)
        if ([r, g, b].join() === TEAL_RGB.join()) continue
        glyph++
        expect(Math.hypot(x + 0.5 - c, y + 0.5 - c), `pixel ${x},${y}`).toBeLessThanOrEqual(0.4 * img.width)
      }
    }
    expect(glyph).toBeGreaterThan(10_000) // the glyph is there at all
  })

  test('favicon.ico holds 16, 32 and 48 px frames: teal glyph, transparent ground', () => {
    const ico = readFileSync(join(frontend, 'public/favicon.ico'))
    expect([ico.readUInt16LE(0), ico.readUInt16LE(2)]).toEqual([0, 1]) // reserved, type icon
    const count = ico.readUInt16LE(4)
    const sizes: number[] = []
    for (let i = 0; i < count; i++) {
      const entry = 6 + 16 * i
      const size = ico[entry]
      sizes.push(size)
      const frame = decodePng(ico.subarray(ico.readUInt32LE(entry + 12), ico.readUInt32LE(entry + 12) + ico.readUInt32LE(entry + 8)))
      expect([frame.width, frame.height]).toEqual([size, size])
      expect(frame.at(0, 0)[3], `${size} px corner`).toBe(0)
      const solid = [...Array(size * size).keys()].map((p) => frame.at(p % size, Math.floor(p / size))).filter((p) => p[3] === 255)
      expect(solid.length, `${size} px glyph`).toBeGreaterThan(size * size * 0.1)
      for (const p of solid) expect(p.slice(0, 3), `${size} px glyph colour`).toEqual(TEAL_RGB)
    }
    expect(sizes).toEqual([16, 32, 48])
  })
})

describe('the reader-facing images', () => {
  const asset = (name: string) => readFileSync(join(repo, 'docs/assets', name))

  test('the social card is an opaque 1280 x 640 PNG under 1 MB', () => {
    const png = asset('social-card.png')
    expect(png.length).toBeLessThan(1_000_000)
    const img = decodePng(png)
    expect([img.width, img.height]).toEqual([1280, 640])
    expect(img.at(0, 0)).toEqual([0x0b, 0x0f, 0x17, 255]) // the dark page colour
    for (let i = 3; i < img.rgba.length; i += 4) if (img.rgba[i] !== 255) throw new Error('transparent pixel in the card')
  })

  test('the README lockups sit on a transparent ground', () => {
    for (const name of ['lockup-light.png', 'lockup-dark.png']) {
      const img = decodePng(asset(name))
      expect([img.width, img.height], name).toEqual([544, 128])
      expect(img.at(0, 0)[3], name).toBe(0)
      expect(img.rgba.some((v, i) => i % 4 === 3 && v === 255), `${name} has a drawn glyph`).toBe(true)
    }
  })

  test('the README header names the product and uses absolute raw URLs (the package index renders it too)', () => {
    const readme = root('README.md')
    const base = 'https://raw.githubusercontent.com/AutomationNexus/StackHull/main/docs/assets/'
    const head = readme.slice(0, readme.indexOf('\n# '))
    expect(head).toContain('<picture>')
    expect(head).toContain('alt="StackHull"')
    const urls = [...head.matchAll(/(?:src|srcset)="([^"]+)"/g)].map((m) => m[1])
    expect(urls).toEqual([`${base}lockup-dark.png`, `${base}lockup-light.png`])
    for (const url of urls) expect(existsSync(join(repo, 'docs/assets', url.slice(base.length))), url).toBe(true)
  })

  test('the docs pages offer the social card to link previews', () => {
    expect(root('mkdocs.yml')).toMatch(/^ {2}custom_dir: overrides$/m)
    const template = root('overrides/main.html')
    expect(template).toContain('assets/social-card.png')
    expect(template).toContain('property="og:image"')
    expect(template).toContain('name="twitter:card" content="summary_large_image"')
  })
})

describe('contrast of the mark against what it is drawn on (3:1, the design system rule for non-text UI)', () => {
  const MIN = 3

  test('the panel mark (accent text token) on the page and on the sidebar surface, in both themes', () => {
    for (const [name, theme] of [['dark', DARK], ['light', LIGHT]] as const) {
      for (const surface of ['bg-page', 'bg-solid']) {
        expect(contrast(theme['accent-text'], theme[surface]), `${name} accent-text on ${surface}`).toBeGreaterThanOrEqual(MIN)
      }
    }
  })

  test('the favicon colours on light and dark browser surfaces', () => {
    expect(contrast(TEAL, LIGHT['bg-page'])).toBeGreaterThanOrEqual(MIN)
    expect(contrast(TEAL, LIGHT['bg-solid'])).toBeGreaterThanOrEqual(MIN)
    expect(contrast(GLYPH_DARK, DARK['bg-page'])).toBeGreaterThanOrEqual(MIN)
    expect(contrast(GLYPH_DARK, DARK['bg-solid'])).toBeGreaterThanOrEqual(MIN)
  })

  test('the ICO glyph on common tab strips, light and dark', () => {
    for (const strip of ['#ffffff', '#dee1e6', '#202124', '#000000']) {
      expect(contrast(TEAL, strip), `${TEAL} on ${strip}`).toBeGreaterThanOrEqual(MIN)
    }
  })

  test('the white glyph on the teal app-icon square', () => {
    expect(contrast('#ffffff', TEAL)).toBeGreaterThanOrEqual(MIN)
  })

  test('the white docs logo on both docs header bars', () => {
    const css = root('docs/stylesheets/extra.css')
    const bar = (scheme: string) =>
      new RegExp(`\\[data-md-color-scheme="${scheme}"\\]\\s*\\{[^}]*--md-primary-fg-color:\\s*(#[0-9a-fA-F]{6})`).exec(css)![1]
    for (const scheme of ['slate', 'default']) {
      expect(contrast('#ffffff', bar(scheme)), `white on the ${scheme} header`).toBeGreaterThanOrEqual(MIN)
    }
  })
})
