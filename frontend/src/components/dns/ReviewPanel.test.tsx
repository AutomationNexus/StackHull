/* the review queue: one checkbox per pending change, Approve/Reject need a pick, and each answer is
   reported in words before the queue reloads. */
import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import type { Schemas } from '../../api/client'
import { res, sent, stubFetch } from '../../test/helpers'
import { ReviewPanel } from './ReviewPanel'

const pending = (over: Record<string, unknown> = {}) => ({
  id: 3, action: 'create', reason: 'a new record', record: { type: 'A', name: 'www', content: '203.0.113.5', owner: 'hull' },
  live: null, ...over,
} as unknown as Schemas['DnsPendingOut'])

afterEach(() => vi.unstubAllGlobals())

test('nothing waiting is said in words', async () => {
  stubFetch({ 'GET /api/dns/pending': res([]) })
  render(<ReviewPanel onChanged={vi.fn()} />)
  expect(await screen.findByText('Nothing waits for review.')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Approve selected' })).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Reject selected' })).toBeDisabled()
})

test('a proxied live record says so', async () => {
  stubFetch({
    'GET /api/dns/pending': res([pending({
      action: 'adopt',
      live: { id: 'f1', type: 'A', name: 'www', content: '198.51.100.9', owner: 'foreign', proxied: true },
    })]),
  })
  render(<ReviewPanel onChanged={vi.fn()} />)
  expect(await screen.findByText('proxied')).toBeInTheDocument()
})

test('a pick enables Approve, which sends its id and reports the run', async () => {
  const f = stubFetch({
    'GET /api/dns/pending': res([pending()]),
    'POST /api/dns/pending/apply': res({ applied: 1, failed: 0, skipped: 0 }),
  })
  const onChanged = vi.fn()
  render(<ReviewPanel onChanged={onChanged} />)
  fireEvent.click(await screen.findByRole('checkbox', { name: 'Select create www' }))
  expect(screen.getByRole('button', { name: 'Approve selected' })).toBeEnabled()
  fireEvent.click(screen.getByRole('button', { name: 'Approve selected' }))
  expect(await screen.findByRole('status')).toHaveTextContent('Approved: 1 applied, 0 failed, 0 skipped.')
  expect(JSON.parse(String(sent(f, 'POST /api/dns/pending/apply')?.body))).toEqual({ ids: [3] })
  expect(onChanged).toHaveBeenCalledTimes(1)
})

test('a pick also enables Reject, which reports the count', async () => {
  stubFetch({
    'GET /api/dns/pending': res([pending()]),
    'POST /api/dns/pending/reject': res({ rejected: 2 }),
  })
  render(<ReviewPanel onChanged={vi.fn()} />)
  fireEvent.click(await screen.findByRole('checkbox', { name: 'Select create www' }))
  fireEvent.click(screen.getByRole('button', { name: 'Reject selected' }))
  expect(await screen.findByRole('status')).toHaveTextContent('Rejected 2.')
})

test('a failed apply is an alert, and the picks stay chosen', async () => {
  stubFetch({
    'GET /api/dns/pending': res([pending()]),
    'POST /api/dns/pending/apply': res({ code: 'conflict', message: 'zone moved' }, 409),
  })
  render(<ReviewPanel onChanged={vi.fn()} />)
  fireEvent.click(await screen.findByRole('checkbox', { name: 'Select create www' }))
  fireEvent.click(screen.getByRole('button', { name: 'Approve selected' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('zone moved')
  expect(screen.getByRole('checkbox', { name: 'Select create www' })).toBeChecked()
})

test('rows that only rewrite an owner note are offered together, and the queue is read again after it', async () => {
  let rows = [pending({ item: 'k3', restamp: true }), pending({ id: 4, item: 'k4', restamp: false })]
  const f = stubFetch({
    'GET /api/dns/pending': () => res(rows),
    'POST /api/dns/pending/restamp': () => {
      rows = []
      return res({ status: 'ok', reason: '', applied: 1, failed: 0, skipped: 0, rows: [{ item: 'k3', status: 'applied', reason: '' }] })
    },
  })
  const onChanged = vi.fn()
  render(<ReviewPanel onChanged={onChanged} />)
  fireEvent.click(await screen.findByRole('button', { name: 'Rewrite owner notes' }))
  fireEvent.click(screen.getByRole('button', { name: 'Rewrite 1 record' }))
  expect(await screen.findByText('Nothing waits for review.')).toBeInTheDocument()
  expect(screen.getByText('Owner notes: 1 rewritten, 0 failed, 0 skipped.')).toBeInTheDocument()
  expect(JSON.parse(String(sent(f, 'POST /api/dns/pending/restamp')?.body))).toEqual({ items: ['k3'] })
  expect(onChanged).toHaveBeenCalledTimes(1)
})
