import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubFetch } from '../../test/helpers'
import { RestampNotes } from './RestampNotes'
import type { Pending } from './types'

const row = (n: number, o: object = {}) => ({ id: n, item: `key-${n}`, restamp: true, record: { type: 'A', name: `h${n}.example.com` }, live: null, ...o }) as unknown as Pending
const show = (rows: Pending[]) => {
  const onDone = vi.fn()
  render(<RestampNotes rows={rows} onDone={onDone} />)
  return onDone
}
const open = async () => {
  await userEvent.click(screen.getByRole('button', { name: 'Rewrite owner notes' }))
  return screen.getByRole('dialog', { name: 'Rewrite the owner notes?' })
}

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

test('rows that change more than the note are not offered', () => {
  show([row(1, { restamp: false })])
  expect(screen.queryByRole('button')).toBeNull()
})

test('it warns about old backups, sends the item keys of the restamp rows and names what was not done', async () => {
  const f = stubFetch({ 'POST /api/dns/pending/restamp': res({
    status: 'partial', reason: 'one record changed', applied: 1, failed: 0, skipped: 1,
    rows: [{ item: 'key-1', status: 'applied', reason: '' }, { item: 'key-2', status: 'skipped', reason: 'it changed since' }],
  }) })
  const onDone = show([row(1), row(2), row(3, { restamp: false })])
  const dialog = await open()
  expect(dialog).toHaveTextContent('Do not restore a DNS backup made before this.')
  expect(dialog).toHaveTextContent('A h1.example.com')
  expect(dialog).not.toHaveTextContent('h3.example.com')
  await userEvent.click(screen.getByRole('button', { name: 'Rewrite 2 records' }))
  expect(await screen.findByRole('status')).toHaveTextContent('Owner notes: 1 rewritten, 0 failed, 1 skipped. one record changed')
  expect(screen.getByRole('list', { name: 'Notes that were not rewritten' })).toHaveTextContent('A h2.example.com: it changed since')
  expect(JSON.parse(sent(f, 'POST /api/dns/pending/restamp')!.body as string)).toEqual({ items: ['key-1', 'key-2'] })
  expect(onDone).toHaveBeenCalledTimes(1)
})

test('a refusal stays in the dialog and changes nothing', async () => {
  stubFetch({ 'POST /api/dns/pending/restamp': res({ code: 'conflict', message: 'the DNS provider is not set' }, 409) })
  const onDone = show([row(1)])
  await open()
  await userEvent.click(screen.getByRole('button', { name: 'Rewrite 1 record' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('the DNS provider is not set')
  expect(onDone).not.toHaveBeenCalled()
})
