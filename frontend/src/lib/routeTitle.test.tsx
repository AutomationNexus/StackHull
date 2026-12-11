import { act, cleanup, render } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { MemoryRouter, useNavigate } from 'react-router'
import { afterEach, describe, expect, test } from 'vitest'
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

  test('an unknown address says so, and still names the product', () => {
    expect(routeTitle('/no/such/page')).toBe('Page not found - StackHull')
    expect(pageName('/jobs/a/b')).toBe('Page not found')
  })

  test('a trailing slash is the same page', () => {
    expect(routeTitle('/jobs/')).toBe(routeTitle('/jobs'))
    expect(routeTitle('/apps/sonarr/')).toBe(routeTitle('/apps/sonarr'))
  })
})

// Every route App.tsx declares gets a title with the product name, so a new route cannot ship with the bare
// browser default. The redirects are skipped: they never stay on their own address.
describe('every route in App.tsx', () => {
  const source = readFileSync(join(import.meta.dirname, '..', 'App.tsx'), 'utf8')
  const routes = [...source.matchAll(/<Route (index|path="([^"]+)")[^>]*?element=\{(<[A-Za-z]+)/g)]
    .map((m) => ({ path: m[1] === 'index' ? '/' : m[2], element: m[3] }))
    .filter((r) => r.element !== '<Redirect' && r.path !== '*' && !r.path.includes('__'))
    .map((r) => (r.path.startsWith('/') ? r.path : `/${r.path}`))

  test('the scan finds the routes (a broken regex must not pass for "no routes")', () => {
    expect(routes.length).toBeGreaterThanOrEqual(30)
    expect(routes).toContain('/')
    expect(routes).toContain('/login')
    expect(routes).toContain('/jobs/:id')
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

  test('a query string or hash does not change the title', () => {
    render(<MemoryRouter initialEntries={['/jobs?status=failed#top']}><Probe /></MemoryRouter>)
    expect(document.title).toBe('Jobs - StackHull')
  })
})
