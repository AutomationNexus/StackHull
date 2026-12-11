/* The browser tab title: one place maps every route to "<page> - StackHull", so a tab, a bookmark and the history
   list all carry the product name. The pages of the sidebar take their label from the nav table (the same words the
   operator clicked); the few routes outside it are listed here. */
import { useEffect } from 'react'
import { matchPath, useLocation } from 'react-router'
import { NAV } from '../nav'

export const PRODUCT = 'StackHull'

/** Routes that are not in the sidebar (detail pages and the two outside the shell), most specific first. The old
 *  addresses redirect before they render, but they still get the destination's title for the first paint. */
const EXTRA: readonly (readonly [pattern: string, page: string])[] = [
  ['/login', 'Sign in'],
  ['/setup', 'Set up'],
  ['/jobs/:id', 'Job details'],
  ['/apps/:id', 'App details'],
  ['/store/custom/:id', 'Custom app'],
  ['/activity', 'Audit log'],
  ['/system/connections', 'App links'],
  ['/system/migration', 'v1 import'],
]

const NOT_FOUND = 'Page not found'

/** The page name for a path: a sidebar entry (exact), one of the extra routes, or "Page not found". */
export function pageName(pathname: string): string {
  const entry = NAV.find((n) => matchPath({ path: n.path, end: true }, pathname) !== null)
  if (entry) return entry.label
  const extra = EXTRA.find(([pattern]) => matchPath({ path: pattern, end: true }, pathname) !== null)
  return extra ? extra[1] : NOT_FOUND
}

/** The full tab title for a path. */
export function routeTitle(pathname: string): string {
  return `${pageName(pathname)} - ${PRODUCT}`
}

/** Keep `document.title` on the current route's title. Call it once, where the routes are. */
export function useRouteTitle(): void {
  const { pathname } = useLocation()
  useEffect(() => {
    document.title = routeTitle(pathname)
  }, [pathname])
}
