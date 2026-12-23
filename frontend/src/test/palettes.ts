/* The palettes as the browser resolves them: the Skyway block of a theme, with another palette's own values on top, over the shared tokens.
   Reads the shipped stylesheets, so a colour change that breaks a contrast rule fails without a browser. */
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { PALETTES } from '../lib/palettes'

const read = (name: string) => readFileSync(join(import.meta.dirname, '../styles', name), 'utf8').replace(/\r\n/g, '\n').replace(/\/\*[\s\S]*?\*\//g, '')
const css = read('palettes.css')
const shared = read('tokens.shared.css')

function block(selector: string, css: string): Record<string, string> | null {
  const at = css.indexOf(`${selector} {`)
  if (at < 0) return null
  const body = css.slice(css.indexOf('{', at) + 1, css.indexOf('}', at))
  return Object.fromEntries([...body.matchAll(/--([\w-]+)\s*:\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]))
}

export type Look = { name: string; palette: string; theme: 'dark' | 'light'; own: string[]; vars: Record<string, string> }

export const LOOKS: Look[] = PALETTES.flatMap(({ id }) => (['dark', 'light'] as const).map((theme) => {
  const scope = theme === 'dark' ? ':root, [data-theme="dark"]' : '\n[data-theme="light"]'
  const inherited = block(scope, shared) // what no palette sets, such as the info colours
  const base = block(scope, css)
  const own = id === 'skyway' ? base : block(`[data-theme="${theme}"][data-pal="${id}"]`, css)
  if (!inherited || !base || !own) throw new Error(`styles/palettes.css has no ${theme} ${id}`)
  return { name: `${id} ${theme}`, palette: id, theme, own: Object.keys(own), vars: { ...inherited, ...base, ...own } }
}))

type Rgba = [number, number, number, number]
function parse(value: string): Rgba {
  const hex = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(value)?.[1]
  if (hex) {
    const full = hex.length === 3 ? [...hex].map((c) => c + c).join('') : hex
    return [0, 2, 4].map((i) => parseInt(full.slice(i, i + 2), 16)).concat(1) as Rgba
  }
  const n = /^rgba\(([^)]+)\)$/.exec(value)?.[1].split(',').map(Number)
  if (n?.length === 4) return n as Rgba
  throw new Error(`not a colour this test can read: ${value}`)
}

/** The colour of `token`, following `var()`. */
export function colour(look: Look, token: string): string {
  const raw = look.vars[token]
  if (!raw) throw new Error(`${look.name}: no --${token}`)
  const alias = /^var\(--([\w-]+)\)$/.exec(raw)
  return alias ? colour(look, alias[1]) : raw
}

/** `top` (may be see-through) painted over the solid `ground`. */
export function over(top: string, ground: string): string {
  const [r, g, b, a] = parse(top)
  const under = parse(ground)
  return `#${[r, g, b].map((c, i) => Math.round(c * a + under[i] * (1 - a)).toString(16).padStart(2, '0')).join('')}`
}

/** WCAG 2.1 contrast of `fg` (may be see-through) on the solid `bg`. */
export function contrast(fg: string, bg: string): number {
  const lum = (c: string) => {
    const [r, g, b] = parse(c).slice(0, 3).map((v) => {
      const s = v / 255
      return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
    })
    return 0.2126 * r + 0.7152 * g + 0.0722 * b
  }
  const [hi, lo] = [lum(over(fg, bg)), lum(bg)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}
