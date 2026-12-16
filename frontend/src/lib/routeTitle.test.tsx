import { act, cleanup, render } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { MemoryRouter, useNavigate } from 'react-router'
import { afterEach, describe, expect, test } from 'vitest'
import { AuthContext, type Auth } from '../auth/context'
import { NAV } from '../nav'
import { pageName, PRODUCT, routeTitle, useRouteTitle } from './routeTitle'

afterEach(() => cleanup())

describe('the title map', () => {
  test('the product name is StackHull', () => {
    expect(PRODUCT).toBe('StackHull')
  })

  test.each(NAV.map((n) => [n.path, n.label]))('%s is titled by its sidebar label, then the product', (path, label) => {
    expect(routeTitle(path)).toBe(`${label} - StackHull`)
  })

  test.each([
    ['/login', 'Sign in'],
    ['/setup', 'Set up'],
    ['/jobs/9f2c', 'Job details'],
    ['/apps/sonarr', 'App details'],
    ['/store/custom/sonarr', 'Custom app'],
    // Old addresses redirect, but they must never flash the not-found title first.
    ['/activity', 'Audit log'],
    ['/system/connections', 'App links'],
    ['/system/migration', 'v1 import'],
  ])('%s is titled %s', (path, page) => {
    expect(routeTitle(path)).toBe(`${page} - StackHull`)
  })

  test('the host name goes first when it is known, and is left out when it is not', () => {
    expect(routeTitle('/login', 'node-a')).toBe('node-a - Sign in - StackHull')
    expect(routeTitle('/login', null)).toBe('Sign in - StackHull')
    expect(routeTitle('/login', '')).toBe('Sign in - StackHull')
  })

  test('an unknown address says so, and still names the product', () => {
    expect(routeTitle('/no/such/page')).toBe('Page not found - StackHull')
    expect(pageName('/jobs/a/b')).toBe('Page not found')
  })

  test('a trailing slash is the same page', () => {
    expect(routeTitle('/jobs/')).toBe(routeTitle('/jobs'))
    expect(routeTitle('/apps/sonarr/')).toBe(routeTitle('/apps/sonarr'))
  })
})

/** One `<Route …>` tag starting at `start`, read past line breaks and the `/>`s nested inside `element={…}`. */
function readRouteTag(source: string, start: number): string | undefined {
  let depth = 0
  let quote: string | null = null
  for (let i = start + 1; i < source.length; i++) {
    const ch = source[i]
    if (quote) {
      if (ch === quote) quote = null
    } else if (ch === '"' || ch === "'") {
      quote = ch
    } else if (ch === '{') {
      depth++
    } else if (ch === '}') {
      depth--
    } else if (ch === '>' && depth === 0) {
      return source.slice(start, i + 1)
    }
  }
  return undefined
}

/** Every `<Route>` in a JSX source with its path and leading element component, however the attributes wrap. */
function scanRoutes(source: string): { path: string | undefined; element: string }[] {
  const out: { path: string | undefined; element: string }[] = []
  for (const match of source.matchAll(/<Route\b/g)) {
    const tag = readRouteTag(source, match.index)
    if (!tag) continue
    const path = /\bpath="([^"]*)"/.exec(tag)?.[1]
    const index = /\bindex\b/.test(tag)
    if (!index && path === undefined) continue // a layout wrapper, not a destination
    const component = /\belement=\{\s*<([A-Za-z]+)/.exec(tag)?.[1]
    out.push({ path: index ? '/' : path, element: component ? `<${component}` : '' })
  }
  return out
}

// Every route App.tsx declares gets a title with the product name, so a new route cannot ship with the bare
// browser default. The redirects are skipped: they never stay on their own address.
describe('every route in App.tsx', () => {
  const source = readFileSync(join(import.meta.dirname, '..', 'App.tsx'), 'utf8')
  const routes = scanRoutes(source)
    .filter((r) => r.element !== '<Redirect' && r.path !== '*' && !r.path?.includes('__'))
    .map((r) => (r.path!.startsWith('/') ? r.path! : `/${r.path}`))

  test('the scan finds the routes (a broken regex must not pass for "no routes")', () => {
    expect(routes.length).toBeGreaterThanOrEqual(30)
    expect(routes).toContain('/')
    expect(routes).toContain('/login')
    expect(routes).toContain('/jobs/:id')
  })

  test('a route written across lines is still found', () => {
    const found = scanRoutes('<Route\n  path="jobs/:id"\n  element={<JobDetail />}\n/>')
    expect(found).toEqual([{ path: 'jobs/:id', element: '<JobDetail' }])
  })

  test.each(routes)('%s has a title with the product name', (route) => {
    const concrete = route.replace(/:[A-Za-z]+/g, 'x1')
    const title = routeTitle(concrete)
    expect(title, route).toMatch(/ - StackHull$/)
    expect(pageName(concrete), route).not.toBe('Page not found')
  })
})

describe('useRouteTitle', () => {
  let go: (to: string) => void = () => undefined
  function Probe() {
    useRouteTitle()
    const navigate = useNavigate()
    go = (to) => void navigate(to)
    return null
  }

  test('sets the title on mount and follows the route', () => {
    document.title = 'something else'
    render(<MemoryRouter initialEntries={['/attention']}><Probe /></MemoryRouter>)
    expect(document.title).toBe('Needs attention - StackHull')
    act(() => go('/jobs/abc'))
    expect(document.title).toBe('Job details - StackHull')
    act(() => go('/nowhere'))
    expect(document.title).toBe('Page not found - StackHull')
  })

  test('the host name from the auth context leads the title', () => {
    const auth = { hostName: 'node-a' } as unknown as Auth
    render(<AuthContext.Provider value={auth}><MemoryRouter initialEntries={['/jobs']}><Probe /></MemoryRouter></AuthContext.Provider>)
    expect(document.title).toBe('node-a - Jobs - StackHull')
  })

  test('a query string or hash does not change the title', () => {
    render(<MemoryRouter initialEntries={['/jobs?status=failed#top']}><Probe /></MemoryRouter>)
    expect(document.title).toBe('Jobs - StackHull')
  })
})
