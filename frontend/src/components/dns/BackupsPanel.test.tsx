/* zone backups: the empty state, restore confirmation, the result counts, and the write-cap refusal's
   "Restore anyway" (force) path. */
import { fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import type { Schemas } from '../../api/client'
import { res, sent, stubFetch } from '../../test/helpers'
import { BackupsPanel } from './BackupsPanel'

const backup = (over: Record<string, unknown> = {}) => ({
  id: 1, taken_at: '2026-12-01 10:00', reason: 'before a write', record_count: 4, ...over,
} as unknown as Schemas['DnsBackupOut'])

const plan = (over: Record<string, unknown> = {}) => res({ ...{ create: 1, change: 2, delete: 0, deletes: [], skipped: [], over_cap: false }, ...over })

afterEach(() => vi.unstubAllGlobals())

test('no backups says so instead of an empty table', async () => {
  stubFetch({ 'GET /api/dns/backups': res([]) })
  render(<BackupsPanel onChanged={vi.fn()} />)
  expect(await screen.findByRole('heading', { name: 'No backups yet' })).toBeInTheDocument()
  expect(screen.getByText('One is taken before every write.')).toBeInTheDocument()
  expect(screen.queryByRole('table')).toBeNull()
})

test('restore asks first, then reports applied/failed/skipped and reloads the page data', async () => {
  const f = stubFetch({
    'GET /api/dns/backups': res([backup()]),
    'GET /api/dns/backups/1/plan': plan(),
    'POST /api/dns/backups/1/restore': res({ applied: 2, failed: 0, skipped: 1 }),
  })
  const onChanged = vi.fn()
  render(<BackupsPanel onChanged={onChanged} />)
  fireEvent.click(await screen.findByRole('button', { name: 'Restore 2026-12-01 10:00' }))
  const ask = screen.getByRole('dialog', { name: 'Restore 2026-12-01 10:00?' })
  expect(ask).toHaveTextContent(/Records not owned by StackHull are left alone/)
  expect(screen.getByRole('button', { name: 'Confirm restore' })).toBeDisabled() // not before the plan is on screen
  expect(await within(ask).findByText(/creates 1, changes 2 and deletes 0 records/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Confirm restore' }))
  expect(await screen.findByRole('status')).toHaveTextContent('Restored: 2 applied, 0 failed, 1 skipped.')
  expect(onChanged).toHaveBeenCalledTimes(1)
  expect(JSON.parse(String(sent(f, 'POST /api/dns/backups/1/restore')?.body))).toEqual({})
})

test('a write-cap refusal offers Restore anyway, which sends force and can succeed', async () => {
  let n = 0
  const f = stubFetch({
    'GET /api/dns/backups': res([backup()]),
    'GET /api/dns/backups/1/plan': plan(),
    'POST /api/dns/backups/1/restore': () => (++n === 1
      ? res({ code: 'conflict', message: 'The write cap is reached', detail: { status: 'refused' } }, 409)
      : res({ applied: 1, failed: 0, skipped: 0 })),
  })
  render(<BackupsPanel onChanged={vi.fn()} />)
  fireEvent.click(await screen.findByRole('button', { name: 'Restore 2026-12-01 10:00' }))
  await screen.findByText(/creates 1, changes 2/)
  fireEvent.click(screen.getByRole('button', { name: 'Confirm restore' }))
  expect(await screen.findByText('The write cap is reached')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Restore anyway' }))
  expect(await screen.findByRole('status')).toHaveTextContent('Restored: 1 applied, 0 failed, 0 skipped.')
  const restore = f.mock.calls.filter((c) => c[0] === '/api/dns/backups/1/restore').pop()
  expect(JSON.parse(String(restore?.[1]?.body))).toEqual({ force: true })
})

test('the question names every record it deletes, and over the write cap it sends force', async () => {
  const f = stubFetch({
    'GET /api/dns/backups': res([backup()]),
    'GET /api/dns/backups/1/plan': plan({ delete: 2, deletes: ['A new.example.com', 'AAAA new.example.com'], over_cap: true }),
    'POST /api/dns/backups/1/restore': res({ applied: 5, failed: 0, skipped: 0 }),
  })
  render(<BackupsPanel onChanged={vi.fn()} />)
  fireEvent.click(await screen.findByRole('button', { name: 'Restore 2026-12-01 10:00' }))
  const names = await screen.findByRole('list', { name: 'Records to delete' })
  expect(within(names).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['A new.example.com', 'AAAA new.example.com'])
  fireEvent.click(screen.getByRole('button', { name: 'Restore anyway' }))
  expect(await screen.findByRole('status')).toHaveTextContent('Restored: 5 applied')
  expect(JSON.parse(String(sent(f, 'POST /api/dns/backups/1/restore')?.body))).toEqual({ force: true })
})

test('a backup that cannot be restored says why and sends nothing', async () => {
  const f = stubFetch({
    'GET /api/dns/backups': res([backup()]),
    'GET /api/dns/backups/1/plan': res({ code: 'conflict', message: 'dns: the backup was made of another zone', detail: { status: 'skipped' } }, 409),
  })
  render(<BackupsPanel onChanged={vi.fn()} />)
  fireEvent.click(await screen.findByRole('button', { name: 'Restore 2026-12-01 10:00' }))
  expect(await screen.findByText(/made of another zone/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Confirm restore' })).toBeDisabled()
  expect(sent(f, 'POST /api/dns/backups/1/restore')).toBeUndefined()
})
