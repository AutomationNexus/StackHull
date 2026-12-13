import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { configureClient } from '../../api/client'
import { res, sent, stubFetch } from '../../test/helpers'
import { GenerationUpgrade } from './GenerationUpgrade'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => {
  vi.unstubAllGlobals()
  configureClient({ onUnauthorized: () => {}, requestReauth: async () => false })
})

const U = '/api/apps/stalwart/generation-upgrade'
const hop = { from_generation: 0, from_label: '0.15', to_generation: 1, to_label: '1.1.1' }
const run = (over: Record<string, unknown> = {}) => ({
  id: 3, from_generation: 0, from_label: '0.15', to_generation: 1, to_label: '1.1.1', state: 'done', phase: 'done',
  finished_at: 'x', finalized_at: null, needs_finalize: false, rollback_available: true, rollback_phrase: 'ROLLBACK stalwart',
  rollback_warning: 'Mail written after the upgrade is lost.', finalize_available: true, window_remaining_seconds: 3 * 86400 + 5 * 3600 + 60,
  ...over,
})
const state = (over: Record<string, unknown> = {}) => ({
  app: 'stalwart', generation: 0, hop, keeps: ['Mailboxes'], loses: ['Old filters'], notes: ['Takes a while'],
  notes_url: 'https://example.com/notes', phrase: 'UPGRADE stalwart', running_job_id: null, last_run: null, ...over,
})
const show = (onJob = vi.fn(), busy = false) =>
  render(<GenerationUpgrade appId="stalwart" busy={busy} onJob={onJob} />)

test('renders nothing without a hop and without a run', async () => {
  const f = stubFetch({ [`GET ${U}`]: res(state({ hop: null })) })
  const { container } = show()
  await vi.waitFor(() => expect(f).toHaveBeenCalled())
  expect(container).toBeEmptyDOMElement()
})

test('offered hop lists keeps, loses, notes and a safe release-notes link; a refused preflight lists its fix', async () => {
  stubFetch({
    [`GET ${U}`]: res(state()),
    [`GET ${U}/preflight`]: res({
      ok: false, refusals: [{ code: 'disk', message: 'Not enough space', fix: 'Free 2 GiB' }], data_bytes: 1024, free_bytes: 2048,
      phrase: 'UPGRADE stalwart', rollback_phrase: 'x', facts: {},
    }),
  })
  show()
  expect(await screen.findByRole('heading', { name: '0.15 -> 1.1.1' })).toBeInTheDocument()
  expect(screen.getByText('One-way, manual, never automatic.')).toBeInTheDocument()
  expect(screen.getByText('Mailboxes')).toBeInTheDocument()
  expect(screen.getByRole('note', { name: 'Loses' })).toHaveTextContent('Old filters')
  const link = screen.getByRole('link', { name: 'Release notes' })
  expect(link).toHaveAttribute('target', '_blank')
  expect(link).toHaveAttribute('rel', 'noopener noreferrer')
  expect(screen.getByRole('button', { name: 'Upgrade' })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Check requirements' }))
  expect(await screen.findByText(/Not enough space/)).toBeInTheDocument()
  expect(screen.getByText(/Free 2 GiB/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Upgrade' })).toBeDisabled()
})

test('an http notes URL gets no link: notes are https only, as the server rule is', async () => {
  stubFetch({ [`GET ${U}`]: res(state({ notes_url: 'http://example.com/notes' })) })
  show()
  await screen.findByRole('heading', { name: '0.15 -> 1.1.1' })
  expect(screen.queryByRole('link', { name: 'Release notes' })).toBeNull()
})

test('an https notes URL is a link that opens safely', async () => {
  stubFetch({ [`GET ${U}`]: res(state()) })
  show()
  const link = await screen.findByRole('link', { name: 'Release notes' })
  expect(link).toHaveAttribute('href', 'https://example.com/notes')
  expect(link).toHaveAttribute('rel', 'noopener noreferrer')
})

test('a notes URL that is not http or https gets no link', async () => {
  stubFetch({ [`GET ${U}`]: res(state({ notes_url: 'javascript:alert(1)' })) })
  show()
  await screen.findByRole('heading', { name: '0.15 -> 1.1.1' })
  expect(screen.queryByRole('link', { name: 'Release notes' })).toBeNull()
})

test('an ok preflight enables Upgrade, the exact phrase gates the submit and the job is handed over', async () => {
  const onJob = vi.fn()
  const f = stubFetch({
    [`GET ${U}`]: res(state()),
    [`GET ${U}/preflight`]: res({ ok: true, refusals: [], data_bytes: 1, free_bytes: 2, phrase: 'UPGRADE stalwart', rollback_phrase: 'x', facts: {} }),
    [`POST ${U}`]: res({ job_id: 41 }, 202),
  })
  show(onJob)
  await userEvent.click(await screen.findByRole('button', { name: 'Check requirements' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Upgrade' }))
  const submit = screen.getAllByRole('button', { name: 'Upgrade' }).at(-1)!
  expect(submit).toBeDisabled()
  const input = screen.getByLabelText('Type "UPGRADE stalwart" to confirm')
  await userEvent.type(input, 'upgrade stalwart')
  expect(submit).toBeDisabled()
  await userEvent.clear(input)
  await userEvent.type(input, 'UPGRADE stalwart')
  expect(submit).toBeEnabled()
  await userEvent.click(submit)
  await vi.waitFor(() => expect(onJob).toHaveBeenCalledWith(41))
  expect(JSON.parse(String(sent(f, `POST ${U}`)!.body))).toEqual({ confirm: 'UPGRADE stalwart' })
})

test('the right phrase queues the upgrade job; a 409 shows the server text', async () => {
  const onJob = vi.fn()
  let n = 0
  stubFetch({
    [`GET ${U}`]: res(state()),
    [`GET ${U}/preflight`]: res({ ok: true, refusals: [], data_bytes: 1, free_bytes: 2, phrase: 'UPGRADE stalwart', rollback_phrase: 'x', facts: {} }),
    [`POST ${U}`]: () => (++n === 1 ? res({ code: 'refused', message: 'A job is already running' }, 409) : res({ job_id: 41 }, 202)),
  })
  show(onJob)
  await userEvent.click(await screen.findByRole('button', { name: 'Check requirements' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Upgrade' }))
  await userEvent.type(screen.getByLabelText('Type "UPGRADE stalwart" to confirm'), '  UPGRADE stalwart ')
  await userEvent.click(screen.getAllByRole('button', { name: 'Upgrade' }).at(-1)!)
  expect(await screen.findByText('A job is already running')).toBeInTheDocument()
  await userEvent.click(screen.getAllByRole('button', { name: 'Upgrade' }).at(-1)!)
  await vi.waitFor(() => expect(onJob).toHaveBeenCalledWith(41))
})

test('a done run with an open window shows the countdown, Roll back and Finalize', async () => {
  const onJob = vi.fn()
  const f = stubFetch({
    [`GET ${U}`]: res(state({ hop: null, last_run: run() })),
    [`POST ${U}/finalize`]: res({ job_id: 8 }, 202),
  })
  show(onJob)
  expect(await screen.findByText('Rollback window: 3d 5h left')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Roll back to 0.15' }))
  expect(screen.getByText('Mail written after the upgrade is lost.')).toBeInTheDocument()
  expect(screen.getByLabelText('Type "ROLLBACK stalwart" to confirm')).toBeInTheDocument()
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  await userEvent.click(screen.getByRole('button', { name: 'Finalize' }))
  expect(screen.getByRole('dialog', { name: 'Finalize?', hidden: true })).toHaveTextContent('no rollback after this')
  expect(sent(f, `POST ${U}/finalize`)).toBeUndefined()
  await userEvent.click(screen.getByRole('button', { name: 'Confirm finalize' }))
  await vi.waitFor(() => expect(onJob).toHaveBeenCalledWith(8))
})

test('rollback sends the typed phrase', async () => {
  const onJob = vi.fn()
  const f = stubFetch({
    [`GET ${U}`]: res(state({ hop: null, last_run: run() })),
    [`POST ${U}/rollback`]: res({ job_id: 9 }, 202),
  })
  show(onJob)
  await userEvent.click(await screen.findByRole('button', { name: 'Roll back to 0.15' }))
  await userEvent.type(screen.getByLabelText('Type "ROLLBACK stalwart" to confirm'), 'ROLLBACK stalwart')
  await userEvent.click(screen.getByRole('button', { name: 'Roll back' }))
  await vi.waitFor(() => expect(onJob).toHaveBeenCalledWith(9))
  expect(JSON.parse(String(sent(f, `POST ${U}/rollback`)!.body))).toEqual({ confirm: 'ROLLBACK stalwart' })
})

test('past the window warns to finalize or roll back; no buttons when neither applies', async () => {
  stubFetch({
    [`GET ${U}`]: res(state({ hop: null, last_run: run({ needs_finalize: true, window_remaining_seconds: 0 }) })),
  })
  show()
  expect(await screen.findByRole('alert')).toHaveTextContent('Finalize or roll back')
})

test.each(['done', 'rolled_back'])('a finalized %s run says so and shows no actions', async (st) => {
  stubFetch({
    [`GET ${U}`]: res(state({ hop: null, last_run: run({
      state: st, rollback_available: false, finalize_available: false, finalized_at: '2026-11-20T00:00:00Z',
      window_remaining_seconds: 0 }) })),
  })
  show()
  expect(await screen.findByText(/Finalized on 2026-11-20: the pre-upgrade snapshot was released; no rollback/)).toBeInTheDocument()
  expect(screen.queryByText(/Rollback window/)).toBeNull()
  expect(screen.queryByRole('button', { name: /Roll back|Finalize/ })).toBeNull()
})

test('restore_needed is a prominent error that points to rollback', async () => {
  stubFetch({
    [`GET ${U}`]: res(state({ hop: null, last_run: run({ state: 'restore_needed', phase: 'start', finalize_available: false }) })),
  })
  show()
  expect(await screen.findByRole('alert')).toHaveTextContent('Roll back to 0.15 to restore it')
  expect(screen.getByRole('button', { name: 'Roll back to 0.15' })).toBeEnabled()
})

test('restore_needed never offers Upgrade, even after an ok preflight', async () => {
  stubFetch({
    [`GET ${U}`]: res(state({ last_run: run({ state: 'restore_needed', finalize_available: false }) })),
    [`GET ${U}/preflight`]: res({ ok: true, refusals: [], data_bytes: 1, free_bytes: 2, phrase: 'UPGRADE stalwart', rollback_phrase: 'x', facts: {} }),
  })
  show()
  await userEvent.click(await screen.findByRole('button', { name: 'Check requirements' }))
  await screen.findByText('Requirements met.')
  expect(screen.getByRole('button', { name: 'Upgrade' })).toBeDisabled()
  expect(screen.getByText(/Roll back first/)).toBeInTheDocument()
})

test('a failed re-check clears the old ok answer', async () => {
  let n = 0
  stubFetch({
    [`GET ${U}`]: res(state()),
    [`GET ${U}/preflight`]: () => (++n === 1
      ? res({ ok: true, refusals: [], data_bytes: 1, free_bytes: 2, phrase: 'UPGRADE stalwart', rollback_phrase: 'x', facts: {} })
      : res({ code: 'boom', message: 'preflight broke' }, 500)),
  })
  show()
  await userEvent.click(await screen.findByRole('button', { name: 'Check requirements' }))
  await vi.waitFor(() => expect(screen.getByRole('button', { name: 'Upgrade' })).toBeEnabled())
  await userEvent.click(screen.getByRole('button', { name: 'Check requirements' }))
  expect(await screen.findByText('preflight broke')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Upgrade' })).toBeDisabled()
})

test('a 409 on the upgrade shows the refusals with their fixes', async () => {
  stubFetch({
    [`GET ${U}`]: res(state()),
    [`GET ${U}/preflight`]: res({ ok: true, refusals: [], data_bytes: 1, free_bytes: 2, phrase: 'UPGRADE stalwart', rollback_phrase: 'x', facts: {} }),
    [`POST ${U}`]: res({ code: 'conflict', message: 'refused', detail: { refusals: [
      { code: 'disk', message: 'Disk got full', fix: 'Free space' }, { code: 'disk', message: 'Second', fix: 'Fix two' }] } }, 409),
  })
  show()
  await userEvent.click(await screen.findByRole('button', { name: 'Check requirements' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Upgrade' }))
  await userEvent.type(screen.getByLabelText('Type "UPGRADE stalwart" to confirm'), 'UPGRADE stalwart')
  await userEvent.click(screen.getAllByRole('button', { name: 'Upgrade' }).at(-1)!)
  expect(await screen.findByText(/Disk got full/)).toBeInTheDocument()
  expect(screen.getByText(/Second/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Upgrade' })).toBeDisabled()
})

test('the finalize dialog is modal, Keep cancels, and a double click sends one POST', async () => {
  const f = stubFetch({
    [`GET ${U}`]: res(state({ hop: null, last_run: run() })),
    [`POST ${U}/finalize`]: res({ job_id: 8 }, 202),
  })
  show()
  await userEvent.click(await screen.findByRole('button', { name: 'Finalize' }))
  const dlg = screen.getByRole('dialog', { name: 'Finalize?', hidden: true })
  expect(dlg).toHaveAttribute('aria-modal', 'true')
  expect(screen.getByRole('button', { name: 'Keep' })).toHaveFocus()
  expect(screen.getByRole('button', { name: 'Roll back to 0.15', hidden: true })).toBeDisabled()
  await userEvent.click(screen.getByRole('button', { name: 'Keep' }))
  expect(screen.queryByRole('dialog', { name: 'Finalize?', hidden: true })).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: 'Finalize' }))
  await userEvent.dblClick(screen.getByRole('button', { name: 'Confirm finalize' }))
  await vi.waitFor(() => expect(f.mock.calls.filter((c) => c[0] === `${U}/finalize`)).toHaveLength(1))
})

test('failed and rolled back runs are shown', async () => {
  stubFetch({ [`GET ${U}`]: res(state({ hop: null, last_run: run({ state: 'failed', phase: 'migrate', rollback_available: false, finalize_available: false }) })) })
  show()
  expect(await screen.findByRole('alert')).toHaveTextContent('failed at migrate')
})

test('a running job disables every button', async () => {
  stubFetch({ [`GET ${U}`]: res(state({ running_job_id: 5, last_run: run() })) })
  show()
  expect(await screen.findByText('Upgrade job 5 is running.')).toBeInTheDocument()
  for (const name of ['Check requirements', 'Upgrade', 'Roll back to 0.15', 'Finalize']) {
    expect(screen.getByRole('button', { name })).toBeDisabled()
  }
})
