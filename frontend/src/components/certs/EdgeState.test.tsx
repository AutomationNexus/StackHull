import { act, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Schemas } from '../../api/client'
import { res, sentCount, stubEventSource, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { EdgeState } from './EdgeState'

const edge = (o: Partial<Schemas['EdgeStatus']> = {}) => ({
  state: 'running', reason: null, domain: 'example.com', routed_apps: ['whoami'], external_routes: 2, ports_blocked: false, http_port: 80, https_port: 443, ...o,
})

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

test.each([
  [{}, 'Running', '1 app and 2 external routes are reached through it.'],
  [{ state: 'stopped', external_routes: 0 }, 'Stopped', '1 app is reached through it, and cannot be reached now.'],
  [{ state: 'unhealthy', routed_apps: [], external_routes: 1, reason: 'no answer on port 443' }, 'Not answering', '1 external route is reached through it, and cannot be reached now.'],
  [{ state: 'not_needed', routed_apps: [], external_routes: 0 }, 'Not needed', 'Nothing uses it yet. It is installed with the first app on your domain.'],
] as const)('the state in plain words: %o', async (o, badge, text) => {
  stubFetch({ 'GET /api/edge/status': res(edge(o as Partial<Schemas['EdgeStatus']>)) })
  renderAt(<EdgeState />, '/')
  expect(await screen.findByText(badge)).toBeVisible()
  expect(screen.getByText(text)).toBeVisible()
  expect(screen.getByRole('button', { name: 'Repair edge' })).toBeEnabled()
})

test('without a domain there is nothing to repair', async () => {
  stubFetch({ 'GET /api/edge/status': res(edge({ domain: null, state: 'not_needed' })) })
  renderAt(<EdgeState />, '/')
  expect(await screen.findByText(/Set and save a domain first/)).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Repair edge' })).toBeNull()
})

test('a repair is followed to its end, then the state is read again', async () => {
  const es = stubEventSource()
  let now = edge({ state: 'absent', ports_blocked: true })
  const f = stubFetch({
    'GET /api/edge/status': () => res(now),
    'POST /api/edge/repair': res({ job_id: 9 }, 202),
    'GET /api/jobs/9': res({ id: 9, kind: 'edge.repair', status: 'running', target: null, created_at: '2026-12-24T10:00:00Z' }),
  })
  renderAt(<EdgeState />, '/')
  expect(await screen.findByText(/Another program holds port 80 or 443/)).toBeVisible()
  await userEvent.click(screen.getByRole('button', { name: 'Repair edge' }))
  await waitFor(() => expect(es.instances).toHaveLength(1))
  expect(screen.getByRole('button', { name: 'Repair edge' })).toHaveAttribute('aria-busy', 'true')
  now = edge()
  act(() => es.instances[0].emit({ type: 'status', status: 'succeeded' }))
  expect(await screen.findByText('Running')).toBeVisible()
  expect(sentCount(f, 'GET /api/edge/status')).toBeGreaterThan(1)
  expect(screen.getByRole('button', { name: 'Repair edge' })).toBeEnabled()
})

test('a refused repair and a failed read say why', async () => {
  stubFetch({ 'GET /api/edge/status': res(edge()), 'POST /api/edge/repair': res({ code: 'conflict', message: 'a migration is running' }, 409) })
  const { unmount } = renderAt(<EdgeState />, '/')
  await userEvent.click(await screen.findByRole('button', { name: 'Repair edge' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('a migration is running')
  unmount()
  stubFetch({ 'GET /api/edge/status': res({ code: 'internal', message: 'it broke' }, 500) })
  renderAt(<EdgeState />, '/')
  expect(await screen.findByRole('alert')).toHaveTextContent('The state of the edge could not be read: it broke')
})
