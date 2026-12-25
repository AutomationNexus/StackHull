import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Schemas } from '../../api/client'
import { NAV } from '../../nav'
import { FakeEventSource, res, sent, sentCount, stubEventSource, stubFetch } from '../../test/helpers'
import { SelfUpdate } from './SelfUpdate'

beforeEach(() => {
  document.cookie = 'hull_csrf=tok'
  stubEventSource()
})
afterEach(() => vi.unstubAllGlobals())

const info = (o: Partial<Schemas['SelfUpdateOut']> = {}): Schemas['SelfUpdateOut'] => ({
  current: '1.0.0', latest: '1.0.0', update_available: false, in_progress: false, last: null, ...o,
})
const GET = 'GET /api/system/self-update?refresh=true'
const POLL = 'GET /api/system/self-update'

test('up to date: both versions and no Update button', async () => {
  stubFetch({ [GET]: res(info()) })
  render(<SelfUpdate />)
  expect(await screen.findByText('Running 1.0.0')).toBeInTheDocument()
  expect(screen.getByText('Latest 1.0.0')).toBeInTheDocument()
  expect(screen.getByText('Up to date.')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Update/ })).toBeNull()
})

test('update available: the button opens a confirm dialog and Update posts, then the job shows', async () => {
  const f = stubFetch({
    [GET]: res(info({ latest: '1.1.0', update_available: true })),
    'POST /api/system/self-update': res({ job_id: 5, ts: '20261023T100000Z' }, 202),
  })
  render(<SelfUpdate />)
  await userEvent.click(await screen.findByRole('button', { name: 'Update to 1.1.0' }))
  expect(screen.getByText(/The service restarts/)).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Update' }))
  expect(await screen.findByRole('region', { name: 'Job 5' })).toBeInTheDocument()
  expect(JSON.parse(sent(f, 'POST /api/system/self-update')!.body as string)).toEqual({ version: '1.1.0' })
  expect(screen.getByText(/An update is in progress/)).toHaveAttribute('role', 'status')
})

const startUpdate = async (after: () => Schemas['SelfUpdateOut'] | null) => {
  const f = stubFetch({
    [GET]: res(info({ latest: '1.1.0', update_available: true })),
    [POLL]: () => {
      const now = after()
      return now ? res(now) : res({ code: 'internal', message: 'restarting' }, 503) // null: the panel does not answer
    },
    'POST /api/system/self-update': res({ job_id: 5, ts: '20261023T100000Z' }, 202),
  })
  render(<SelfUpdate />)
  await userEvent.click(await screen.findByRole('button', { name: 'Update to 1.1.0' }))
  await userEvent.click(screen.getByRole('button', { name: 'Update' }))
  await screen.findByRole('region', { name: 'Job 5' })
  expect(screen.getByText(/An update is in progress/)).toBeInTheDocument()
  return f
}

test.each(['failed', 'cancelled', 'interrupted'])('a job that ended as %s before the swap gives the page back and keeps its log', async (status) => {
  await startUpdate(() => info({ latest: '1.1.0', update_available: true }))
  act(() => FakeEventSource.instances[0].emit({ type: 'status', status }))
  expect(await screen.findByRole('button', { name: 'Update to 1.1.0' })).toBeEnabled()
  expect(screen.queryByText(/An update is in progress/)).toBeNull()
  expect(screen.queryByText(/reconnects by itself/)).toBeNull()
  expect(within(screen.getByRole('region', { name: 'Job 5' })).getByText(`Job ${status}.`)).toBeInTheDocument()
})

test('a job that failed while the server still finishes the update keeps saying so', async () => {
  const f = await startUpdate(() => info({ latest: '1.1.0', update_available: true, in_progress: true }))
  act(() => FakeEventSource.instances[0].emit({ type: 'status', status: 'interrupted' }))
  await vi.waitFor(() => expect(sentCount(f, POLL)).toBeGreaterThan(0))
  expect(screen.getByText(/An update is in progress/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Update to 1.1.0' })).toBeNull()
})

test('after a job was interrupted, a failed read gives nothing back and the page asks again until it gets an answer', async () => {
  let answers = false
  const f = await startUpdate(() => (answers ? info({ latest: '1.1.0', update_available: true }) : null))
  act(() => FakeEventSource.instances[0].emit({ type: 'status', status: 'interrupted' }))
  // the read of the end, then one of the polls: both without an answer
  await vi.waitFor(() => expect(sentCount(f, POLL)).toBeGreaterThan(1), { timeout: 10_000 })
  expect(screen.getByText(/An update is in progress/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Update to 1.1.0' })).toBeNull()
  answers = true
  expect(await screen.findByRole('button', { name: 'Update to 1.1.0' }, { timeout: 10_000 })).toBeEnabled()
  expect(screen.queryByText(/An update is in progress/)).toBeNull()
})

test('a job that succeeded waits for the restarted panel to report the result', async () => {
  await startUpdate(() => info({ latest: '1.1.0', update_available: true }))
  act(() => FakeEventSource.instances[0].emit({ type: 'status', status: 'succeeded' }))
  expect(await screen.findByText('Finished successfully.')).toBeInTheDocument()
  expect(screen.getByText(/An update is in progress/)).toBeInTheDocument()
})

test('cancel in the dialog posts nothing', async () => {
  const f = stubFetch({ [GET]: res(info({ latest: '1.1.0', update_available: true })) })
  render(<SelfUpdate />)
  await userEvent.click(await screen.findByRole('button', { name: 'Update to 1.1.0' }))
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(sent(f, 'POST /api/system/self-update')).toBeUndefined()
})

test('running: an update in progress hides the button', async () => {
  stubFetch({
    [GET]: res(info({
      latest: '1.1.0', update_available: true, in_progress: true,
      last: { ts: 't', state: 'running', version_from: '1.0.0', version_to: '1.1.0', reason: null, kind: 'update', auto: false },
    })),
  })
  render(<SelfUpdate />)
  expect(await screen.findByRole('status')).toHaveTextContent('in progress')
  expect(screen.queryByRole('button', { name: /Update/ })).toBeNull()
  expect(screen.getByText('Running: 1.0.0 to 1.1.0')).toBeInTheDocument()
})

test('rolled back: the last result is an alert that says the old version was restored', async () => {
  stubFetch({
    [GET]: res(info({
      latest: '1.1.0', update_available: true,
      last: { ts: 't', state: 'rolled_back', version_from: '1.0.0', version_to: '1.1.0', reason: 'timeout', kind: 'update', auto: false },
    })),
  })
  render(<SelfUpdate />)
  expect(await screen.findByRole('alert')).toHaveTextContent('Rolled back: 1.0.0 to 1.1.0 (timeout)')
  expect(screen.getByText(/previous version and its database were restored/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Update to 1.1.0' })).toBeInTheDocument()
})

test('the page is in the settings nav', () => {
  expect(NAV).toContainEqual({ path: '/system/self-update', label: 'StackHull updates', section: 'Settings' })
})

test('the heading is the name the menu uses', async () => {
  stubFetch({ [GET]: res(info()) })
  render(<SelfUpdate />)
  const label = NAV.find((n) => n.path === '/system/self-update')!.label
  expect(await screen.findByRole('heading', { level: 1 })).toHaveTextContent(label)
})

test('versions are a key-value list, and the last result is a badge beside its message', async () => {
  stubFetch({
    [GET]: res(info({ last: { ts: 't', state: 'ok', version_from: '0.9.0', version_to: '1.0.0', reason: null, kind: 'update', auto: false } })),
  })
  render(<SelfUpdate />)
  const version = await screen.findByRole('region', { name: 'Version' })
  expect(within(version).getAllByRole('term').map((t) => t.textContent)).toEqual(['This panel', 'PyPI', 'State'])
  expect(within(version).getByText('Up to date.')).toBeInTheDocument()
  const result = screen.getByRole('region', { name: 'Last result' })
  expect(within(result).getByText('Updated', { selector: '.badge' })).toBeInTheDocument()
  expect(within(result).getByText('Updated: 0.9.0 to 1.0.0')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).toBeNull()
})

test('PyPI unreachable is a warning, not a blank, and offers no update', async () => {
  stubFetch({ [GET]: res(info({ latest: null })) })
  render(<SelfUpdate />)
  expect(await screen.findByText(/could not be checked \(PyPI is unreachable\)/)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Update/ })).toBeNull()
})

test('a failed first load shows the server message instead of an endless placeholder', async () => {
  stubFetch({ [GET]: res({ code: 'internal', message: 'the version check failed' }, 500) })
  render(<SelfUpdate />)
  expect(await screen.findByRole('alert')).toHaveTextContent('the version check failed')
  expect(screen.getByRole('region', { name: 'Version' })).not.toHaveAttribute('aria-busy')
})

test('a specific version is installed after a confirm, and a refusal stays in the dialog', async () => {
  let n = 0
  const f = stubFetch({
    [GET]: res(info()),
    'POST /api/system/self-update': () => (++n === 1 ? res({ code: 'conflict', message: 'there is no release 1.2.0' }, 409) : res({ job_id: 6, ts: '20261224T100000Z' }, 202)),
  })
  render(<SelfUpdate />)
  await userEvent.click(await screen.findByText('Choose a specific version'))
  await userEvent.type(screen.getByRole('textbox', { name: /Version/ }), '1.2.0{Enter}')
  const dialog = screen.getByRole('dialog', { name: 'Install StackHull 1.2.0?' })
  await userEvent.click(within(dialog).getByRole('button', { name: 'Install' }))
  expect(await within(dialog).findByRole('alert')).toHaveTextContent('there is no release 1.2.0')
  await userEvent.click(within(dialog).getByRole('button', { name: 'Install' }))
  expect(await screen.findByRole('region', { name: 'Job 6' })).toBeInTheDocument()
  expect(JSON.parse(sent(f, 'POST /api/system/self-update')!.body as string)).toEqual({ version: '1.2.0' })
})
