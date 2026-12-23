/* The breadcrumb: derived from the route and nav.ts, never from the page body. It is only worth its space when there
   is a level to go back to, so the first page of a menu entry has none, and neither has a page the area's tabs already
   point at. `/store/custom/new` reads "Store / Custom / New"; the last crumb is where you are. */
import { areaOf, MAIN_NAV, pageOf } from '../../nav'

export interface Crumb {
  label: string
  /** Present when the crumb links somewhere; the last crumb never does. */
  to?: string
}

function humanise(segment: string): string {
  const words = segment.replace(/[-_]+/g, ' ').trim()
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : words
}

export function crumbsFor(pathname: string): Crumb[] {
  const path = pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname
  const page = pageOf(path)
  const area = areaOf(path)
  const rest = (page && page.path !== '/' ? path.slice(page.path.length) : path).split('/').filter(Boolean).map((s) => ({ label: humanise(s) }))
  if (!page || !area) return [{ label: MAIN_NAV[0].label, to: '/' }, ...rest]
  if (rest.length === 0 && area.pages.some((p) => p.path === page.path)) return []
  const crumbs: Crumb[] = [{ label: area.label, to: area.path }]
  // The area's first page is the area itself: "Apps / Sonarr", not "Apps / Installed / Sonarr".
  if (page.path !== area.path) crumbs.push({ label: page.label, to: page.path })
  return [...crumbs, ...rest].map((c, i, all) => (i === all.length - 1 ? { label: c.label } : c))
}
