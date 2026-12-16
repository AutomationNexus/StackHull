import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubEventSource, stubFetch } from '../test/helpers'
import type { Edge } from './edge'
import { EdgeLine } from './EdgeLine'

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
})
afterEach(() => vi.unstubAllGlobals())

const PING = 'Traefik is running but its health check (/ping) does not answer'
const edge = (over: Partial<Edge> = {}): Edge => ({ needed: true, state: 'running', action: 'none', reason: null, ...over })
const broken = edge({ state: 'unhealthy', action: 'repair', reason: PING })

function show(e: Edge, over: { what?: 'app' | 'stack'; onLan?: () => void } = {}) {
  const onRepaired = vi.fn()
  render(<EdgeLine edge={e} what={over.what ?? 'app'} reasonId="why" onRepaired={onRepaired} onLan={over.onLan} />)
  return { onRepaired }
}

test('Running is an ok badge on the Edge (Traefik) row, with nothing to press', () => {
  show(edge())
  expect(screen.getByRole('term')).toHaveTextContent('Edge (Traefik)')
  expect(screen.getByText('Running')).toHaveAttribute('data-tone', 'ok')
  expect(screen.queryByRole('button')).toBeNull()
})

test.each([['app'], ['stack']] as const)('an absent edge comes with this %s', (what) => {
  show(edge({ state: 'absent', action: 'install', reason: 'Traefik is not installed' }), { what })
  const line = screen.getByText(`Will be installed and started with this ${what}`)
  expect(line).toHaveAttribute('data-tone', 'info')
  expect(line).toHaveAttribute('id', 'why')
  expect(screen.queryByRole('button')).toBeNull()
})

test('a broken edge is a warning with its reason, and the id the install button is described by', () => {
  show(broken)
  const why = screen.getByText(`Not running: ${PING}`)
  expect(why).toHaveAttribute('data-tone', 'warn')
  expect(why).toHaveAttribute('role', 'status')
  expect(why).toHaveAttribute('id', 'why')
})

test('Install on LAN instead is the caller\'s: it shows only when given, and calls back', async () => {
  const onLan = vi.fn()
  const { rerender } = render(<EdgeLine edge={broken} what="app" onRepaired={vi.fn()} onLan={onLan} />)
  await userEvent.click(screen.getByRole('button', { name: 'Install on LAN instead' }))
  expect(onLan).toHaveBeenCalledTimes(1)
  rerender(<EdgeLine edge={broken} what="stack" onRepaired={vi.fn()} />)
  expect(screen.queryByRole('button', { name: 'Install on LAN instead' })).toBeNull()
  expect(screen.getByRole('button', { name: 'Repair edge' })).toBeInTheDocument()
})

test('Repair edge posts the repair, shows the job and tells the caller once, when the job has ended', async () => {
  const ES = stubEventSource()
  const f = stubFetch({ 'POST /api/edge/repair': res({ job_id: 9 }, 202) })
  const { onRepaired } = show(broken, { onLan: vi.fn() })
  await userEvent.click(screen.getByRole('button', { name: 'Repair edge' }))
  expect(sent(f, 'POST /api/edge/repair')?.headers['X-CSRF-Token']).toBe('tok')
  expect(await screen.findByRole('region', { name: 'Job 9' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Repair edge' })).toHaveAttribute('aria-busy', 'true')
  expect(screen.getByRole('button', { name: 'Install on LAN instead' })).toBeDisabled() // not while the repair runs
  expect(onRepaired).not.toHaveBeenCalled()
  act(() => ES.instances[0].emit({ type: 'status', status: 'failed' }))
  expect(onRepaired).toHaveBeenCalledTimes(1)
  expect(screen.getByRole('button', { name: 'Repair edge' })).toBeEnabled()
  expect(screen.getByRole('button', { name: 'Install on LAN instead' })).toBeEnabled()
})

test('a refused repair shows the API message, starts no job and can be pressed again', async () => {
  stubFetch({ 'POST /api/edge/repair': res({ code: 'conflict', message: 'a migration is running' }, 409) })
  const { onRepaired } = show(broken)
  await userEvent.click(screen.getByRole('button', { name: 'Repair edge' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('a migration is running')
  expect(screen.queryByRole('region')).toBeNull()
  expect(screen.getByRole('button', { name: 'Repair edge' })).toBeEnabled()
  expect(onRepaired).not.toHaveBeenCalled()
})
