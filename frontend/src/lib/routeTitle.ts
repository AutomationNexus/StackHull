/* The browser tab title: one place maps every route to "<page> - StackHull", or "<host> - <page> - StackHull" once
   the host's name is known (host first, so it survives a truncated tab), so a tab, a bookmark and the history
   list all carry the product name and tell several hosts apart. The pages of the sidebar take their label from the nav table (the same words the
   operator clicked); the few routes outside it are listed here. */
import { useContext, useEffect } from 'react'
import { matchPath, useLocation } from 'react-router'
import { AuthContext } from '../auth/context'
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

/** The full tab title for a path; the host name goes first when there is one. */
export function routeTitle(pathname: string, host?: string | null): string {
  const title = `${pageName(pathname)} - ${PRODUCT}`
  return host ? `${host} - ${title}` : title
}

/** Keep `document.title` on the current route's title. Call it once, where the routes are. */
export function useRouteTitle(): void {
  const { pathname } = useLocation()
  // Read the context directly: the hook is also used where no auth provider is mounted, and then there is no name.
  const host = useContext(AuthContext)?.hostName ?? null
  useEffect(() => {
    document.title = routeTitle(pathname, host)
  }, [pathname, host])
}
