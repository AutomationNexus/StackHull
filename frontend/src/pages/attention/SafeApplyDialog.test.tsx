import { screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { SafeApplyDialog } from './SafeApplyDialog'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

const entry = (over: Record<string, unknown> = {}) => ({
  app: 'sonarr', container: 'main', image: 'example.test/sonarr', current: '4.0.1', target: '4.0.2', bump: 'patch', ...over,
})
const plan = (over: Record<string, unknown> = {}) => ({
  entries: [entry(), entry({ app: 'radarr', container: 'main', current: '5.1', target: '5.2', bump: 'minor' })],
  gated: [{ app: 'adguard', container: 'main', tag: '1.0.1', reason: 'major' }],
  ...over,
})

test('lists exactly what is safe, names what is left for a manual apply, then queues it', async () => {
  const f = stubFetch({
    'GET /api/updates/plan': res(plan()),
    'POST /api/updates/apply': res({ job_ids: [11, 12] }, 202),
  })
  const onQueued = vi.fn()
  renderAt(<SafeApplyDialog onClose={vi.fn()} onQueued={onQueued} />, '/attention')
  expect(await screen.findByText('sonarr main 4.0.1 → 4.0.2 (patch)')).toBeInTheDocument()
  expect(screen.getByText('radarr main 5.1 → 5.2 (minor)')).toBeInTheDocument()
  expect(screen.getByText(/adguard 1.0.1 \(a major release\)/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Apply 2 safe updates' }))
  expect(JSON.parse(sent(f, 'POST /api/updates/apply')!.body as string)).toEqual({ all: true, safe: true })
  expect(await screen.findByText('Queued 2 update jobs.')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Job 11' })).toHaveAttribute('href', '/jobs/11')
  expect(screen.getByRole('link', { name: 'Job 12' })).toHaveAttribute('href', '/jobs/12')
  expect(onQueued).toHaveBeenCalledTimes(1)
})

test('an empty plan says so instead of offering the button', async () => {
  stubFetch({ 'GET /api/updates/plan': res(plan({ entries: [], gated: [] })) })
  renderAt(<SafeApplyDialog onClose={vi.fn()} onQueued={vi.fn()} />, '/attention')
  expect(await screen.findByText('Nothing is safe to apply right now.')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Apply .* safe/ })).toBeNull()
})

test('a plan that cannot be read is an alert, and the dialog still closes', async () => {
  const onClose = vi.fn()
  stubFetch({ 'GET /api/updates/plan': res({ code: 'internal', message: 'plan failed' }, 500) })
  renderAt(<SafeApplyDialog onClose={onClose} onQueued={vi.fn()} />, '/attention')
  expect(await screen.findByText('plan failed')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(onClose).toHaveBeenCalled()
})

test('a refused apply keeps the dialog open with the server message', async () => {
  stubFetch({
    'GET /api/updates/plan': res(plan()),
    'POST /api/updates/apply': res({ code: 'conflict', message: 'a run is already queued' }, 409),
  })
  renderAt(<SafeApplyDialog onClose={vi.fn()} onQueued={vi.fn()} />, '/attention')
  await userEvent.click(await screen.findByRole('button', { name: 'Apply 2 safe updates' }))
  expect(await screen.findByText('a run is already queued')).toBeInTheDocument()
})
