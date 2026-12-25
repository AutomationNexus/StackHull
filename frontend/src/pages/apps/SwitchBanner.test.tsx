import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { configureClient } from '../../api/client'
import { res, sent, stubFetch } from '../../test/helpers'
import { SwitchAliases, SwitchBanner } from './SwitchBanner'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => {
  vi.unstubAllGlobals()
  configureClient({ onUnauthorized: () => {}, requestReauth: async () => false })
})

const sw = (over: Record<string, unknown> = {}) => ({
  id: 4, group: 'remote-desktop', from_app: 'betterdesk', to_app: 'rustdesk', job_id: 1, state: 'parked', phase: 'parked',
  snapshot_id: null, retained_path: null, window_end: '2026-12-01T02:00:00Z', window_expired: false, keep_days: 7,
  carried: [], not_carried: [], aliases: [], warnings: [], error: null, failed_phase: null, restored: null,
  rollback_error: null, rollback_warnings: [], aliases_dropped: [], created_at: 'x', updated_at: 'x', ...over,
})
const show = (s: object, onJob = vi.fn()) =>
  render(<MemoryRouter><SwitchBanner sw={s as never} link onJob={onJob} /></MemoryRouter>)

test('a parked app shows its date, and a link to the new app', () => {
  show(sw())
  const banner = screen.getByRole('status')
  expect(banner).toHaveTextContent('betterdesk is parked until 2026-12-01.')
  expect(banner).toHaveAttribute('data-tone', 'neutral')
  expect(screen.getByRole('link', { name: 'Open rustdesk' })).toHaveAttribute('href', '/apps/rustdesk')
})

test('past the window the banner is a warning and both actions stay', () => {
  show(sw({ window_expired: true }))
  const banner = screen.getByRole('alert')
  expect(banner).toHaveTextContent('rollback window for betterdesk ended on 2026-12-01')
  expect(banner).toHaveAttribute('data-tone', 'warn')
  expect(screen.getByRole('button', { name: 'Roll back to betterdesk' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Finalize betterdesk' })).toBeInTheDocument()
})

test('rollback asks first, with the data-loss sentence, then queues the job', async () => {
  const onJob = vi.fn()
  const f = stubFetch({ 'POST /api/switches/4/rollback': res({ job_id: 12 }, 202) })
  show(sw(), onJob)
  await userEvent.click(screen.getByRole('button', { name: 'Roll back to betterdesk' }))
  expect(screen.getByRole('dialog', { name: 'Roll back to betterdesk?' })).toHaveTextContent('data created in the new app during the window is lost')
  expect(sent(f, 'POST /api/switches/4/rollback')).toBeUndefined()
  await userEvent.click(screen.getByRole('button', { name: 'Confirm rollback' }))
  await vi.waitFor(() => expect(onJob).toHaveBeenCalledWith(12))
})

test('Keep sends nothing and gives the focus back, and a refused rollback says so in the question', async () => {
  const f = stubFetch({ 'POST /api/switches/4/rollback': res({ code: 'conflict', message: 'a job is running' }, 409) })
  show(sw())
  const ask = screen.getByRole('button', { name: 'Roll back to betterdesk' })
  await userEvent.click(ask)
  await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Keep' }))
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(ask).toHaveFocus()
  expect(sent(f, 'POST /api/switches/4/rollback')).toBeUndefined()
  await userEvent.click(ask)
  await userEvent.click(screen.getByRole('button', { name: 'Confirm rollback' }))
  expect(await within(screen.getByRole('dialog')).findByRole('alert')).toHaveTextContent('a job is running')
})

test('rollback asks for a re-auth and retries once', async () => {
  const requestReauth = vi.fn(async () => true)
  configureClient({ onUnauthorized: () => {}, requestReauth })
  let n = 0
  stubFetch({
    'POST /api/switches/4/rollback': () => (++n === 1 ? res({ code: 'reauth_required', message: 'password' }, 403) : res({ job_id: 3 }, 202)),
  })
  const onJob = vi.fn()
  show(sw(), onJob)
  await userEvent.click(screen.getByRole('button', { name: 'Roll back to betterdesk' }))
  await userEvent.click(screen.getByRole('button', { name: 'Confirm rollback' }))
  await vi.waitFor(() => expect(onJob).toHaveBeenCalledWith(3))
  expect(requestReauth).toHaveBeenCalledTimes(1)
})

test('finalize needs the typed phrase FINALIZE <from>', async () => {
  const onJob = vi.fn()
  const f = stubFetch({ 'POST /api/switches/4/finalize': res({ job_id: 15 }, 202) })
  show(sw(), onJob)
  await userEvent.click(screen.getByRole('button', { name: 'Finalize betterdesk' }))
  const confirm = screen.getByRole('button', { name: 'Finalize' })
  expect(confirm).toBeDisabled()
  await userEvent.type(screen.getByLabelText('Type "FINALIZE betterdesk" to confirm'), 'FINALIZE betterdesk')
  await userEvent.click(confirm)
  await vi.waitFor(() => expect(onJob).toHaveBeenCalledWith(15))
  expect(JSON.parse(sent(f, 'POST /api/switches/4/finalize')?.body as string)).toEqual({ confirm: 'FINALIZE betterdesk' })
})

test('a rolled back switch finalizes the new app and shows the rollback fields', async () => {
  show(sw({
    state: 'rolled_back', restored: true, retained_path: '/srv/hull/rustdesk.parked',
    rollback_warnings: ['reinstalled at the bundled tag'], rollback_error: null,
  }))
  expect(screen.getByText('The old app was restored.')).toBeInTheDocument()
  expect(screen.getByText('reinstalled at the bundled tag')).toBeInTheDocument()
  expect(screen.getByText('/srv/hull/rustdesk.parked')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Roll back/ })).toBeNull()
  expect(screen.getByRole('button', { name: 'Finalize rustdesk' })).toBeInTheDocument()
})

const aliasGroup = {
  group: 'remote-desktop', title: 'remote-desktop server', fqdn: null, members: [], installed: [],
  installed_member: 'rustdesk', parked: [], active_switch: null, exclusive: true, name: 'desk',
  aliases: [{ label: 'betterdesk', name: 'betterdesk.example.com', from_app: 'betterdesk', switch_id: 4, created_at: 'x' }],
}
const DEL = 'DELETE /api/switch-groups/remote-desktop/aliases/betterdesk'
const removed = { group: 'remote-desktop', label: 'betterdesk', dns_job_id: 2, dns_note: 'the DNS delete waits in DNS review' }

test('removing an alias asks first, then says the DNS delete waits in review', async () => {
  const onChanged = vi.fn()
  const f = stubFetch({ [DEL]: res(removed) })
  render(<SwitchAliases group={{ ...aliasGroup, fqdn: 'desk.example.com' }} onChanged={onChanged} />)
  expect(screen.getByText('desk.example.com')).toBeInTheDocument()
  const spoken = screen.getByRole('status') // there before it speaks, or a screen reader misses the result
  expect(spoken).toBeEmptyDOMElement()
  await userEvent.click(screen.getByRole('button', { name: 'Remove betterdesk' }))
  expect(screen.getByRole('dialog', { name: 'Remove the alias betterdesk.example.com?' })).toBeInTheDocument()
  expect(sent(f, DEL)).toBeUndefined() // not before the confirm
  await userEvent.click(screen.getByRole('button', { name: 'Confirm remove' }))
  await vi.waitFor(() => expect(spoken).toHaveTextContent('the DNS delete waits in DNS review'))
  expect(sent(f, DEL)?.headers['X-CSRF-Token']).toBe('tok')
  expect(onChanged).toHaveBeenCalled()
})

test('the alias removal needs a re-auth and retries once', async () => {
  const requestReauth = vi.fn(async () => true)
  configureClient({ onUnauthorized: () => {}, requestReauth })
  let n = 0
  stubFetch({ [DEL]: () => (++n === 1 ? res({ code: 'reauth_required', message: 'password' }, 403) : res(removed)) })
  render(<SwitchAliases group={aliasGroup} onChanged={vi.fn()} />)
  await userEvent.click(screen.getByRole('button', { name: 'Remove betterdesk' }))
  await userEvent.click(screen.getByRole('button', { name: 'Confirm remove' }))
  await vi.waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('DNS review'))
  expect(requestReauth).toHaveBeenCalledTimes(1)
})

test('the result message stays when the last alias is gone', async () => {
  stubFetch({ [DEL]: res(removed) })
  const { rerender } = render(<SwitchAliases group={aliasGroup} onChanged={vi.fn()} />)
  await userEvent.click(screen.getByRole('button', { name: 'Remove betterdesk' }))
  await userEvent.click(screen.getByRole('button', { name: 'Confirm remove' }))
  await vi.waitFor(() => expect(screen.getByRole('status')).not.toBeEmptyDOMElement())
  rerender(<SwitchAliases group={{ ...aliasGroup, aliases: [] }} onChanged={vi.fn()} />) // the reload came back empty
  expect(screen.getByRole('status')).toHaveTextContent('the DNS delete waits in DNS review')
})
