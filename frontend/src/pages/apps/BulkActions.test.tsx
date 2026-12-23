import { act, cleanup, fireEvent, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sentCount, stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import type { Tile } from '../dashboard/appLink'
import { BulkActions } from './BulkActions'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals() })

const APPS = [{ id: 'plex', name: 'Plex' }, { id: 'radarr', name: 'Radarr' }, { id: 'sonarr', name: 'Sonarr' }] as Tile[]
const free = (id: string, needed: string[] = []) => res({ app: id, required_by: needed, linked_by: [], confirm_required: needed.length > 0 })
const DEPENDENTS = { 'GET /api/apps/plex/dependents': free('plex', ['overseerr']), 'GET /api/apps/radarr/dependents': free('radarr'), 'GET /api/apps/sonarr/dependents': free('sonarr') }

function setup() {
  const calls = { onClear: vi.fn(), onEnd: vi.fn() }
  renderAt(<BulkActions selected={APPS} hidden={0} {...calls} />, '/apps')
  return calls
}

test('one question for all, one job per app, and a refusal in the middle does not stop or hide the rest', async () => {
  const f = stubFetch({ ...DEPENDENTS,
    'POST /api/apps/plex/stop?confirm=true': res({ job_id: 1 }, 202),
    'POST /api/apps/radarr/stop': res({ code: 'conflict', message: 'a job is running' }, 409),
    'POST /api/apps/sonarr/stop': res({ job_id: 3 }, 202),
  })
  const c = setup()
  await userEvent.click(screen.getByRole('button', { name: 'Stop' }))
  const dialog = await screen.findByRole('dialog', { name: 'Stop 3 apps?' })
  expect(within(dialog).getByText('Needed by: overseerr').closest('li')).toHaveTextContent('Plex')
  expect(sentCount(f, 'POST /api/apps/sonarr/stop')).toBe(0)
  await userEvent.click(within(dialog).getByRole('button', { name: 'Stop 3 apps' }))
  const list = await screen.findByRole('list', { name: 'Result per app' })
  await screen.findByRole('link', { name: 'Job 3' })
  const [plex, radarr, sonarr] = within(list).getAllByRole('listitem')
  expect(plex).toHaveTextContent('queued')
  expect(radarr).toHaveTextContent('refused')
  expect(radarr).toHaveTextContent('a job is running')
  expect(sonarr).toHaveTextContent('queued')
  expect(c.onClear).toHaveBeenCalledOnce()
})

test('Cancel sends nothing', async () => {
  const f = stubFetch(DEPENDENTS)
  setup()
  await userEvent.click(screen.getByRole('button', { name: 'Restart' }))
  const dialog = await screen.findByRole('dialog', { name: 'Restart 3 apps?' })
  expect(within(dialog).getByRole('note')).toHaveTextContent(/briefly pause/)
  await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
  expect(f.mock.calls.filter((x) => x[1]?.method === 'POST')).toHaveLength(0)
})

test('nothing to update is said without a question', async () => {
  stubFetch({ 'GET /api/updates': res([]) })
  setup()
  await userEvent.click(screen.getByRole('button', { name: 'Update' }))
  const alert = await screen.findByRole('alert')
  expect(alert).toHaveTextContent('Nothing to update')
  expect(within(alert).getAllByText(/no update is waiting/)).toHaveLength(3)
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('each line follows its own job to its end', async () => {
  vi.useFakeTimers()
  const job = (id: number, status: string, error: string | null = null) => res({ id, status, error })
  let first = 'running'
  stubFetch({ ...DEPENDENTS,
    'POST /api/apps/plex/stop?confirm=true': res({ job_id: 1 }, 202), 'POST /api/apps/radarr/stop': res({ job_id: 2 }, 202),
    'POST /api/apps/sonarr/stop': res({ job_id: 3 }, 202),
    'GET /api/jobs/1': () => job(1, first), 'GET /api/jobs/2': job(2, 'failed', 'container did not stop'),
    // job 3 can never be read
  })
  const c = setup()
  const tick = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })
  fireEvent.click(screen.getByRole('button', { name: 'Stop' }))
  await tick(0)
  fireEvent.click(screen.getByRole('button', { name: 'Stop 3 apps' }))
  await tick(0)
  const line = (n: number) => within(screen.getByRole('list', { name: 'Result per app' })).getAllByRole('listitem')[n]
  await tick(2000)
  expect(line(0)).toHaveTextContent('running')
  expect(line(1)).toHaveTextContent('failed')
  expect(line(1)).toHaveTextContent('container did not stop')
  expect(c.onEnd).toHaveBeenCalledTimes(1)
  first = 'succeeded'
  await tick(2000)
  expect(line(0)).toHaveTextContent('succeeded')
  for (let i = 0; i < 5; i++) await tick(2000) // one poll per flush
  expect(line(2)).toHaveTextContent('Could not read how it ended')
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
  expect(screen.queryByRole('list', { name: 'Result per app' })).toBeNull()
})
