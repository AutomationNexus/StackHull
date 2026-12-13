import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { res, sent, stubFetch } from '../../test/helpers'
import { RecoveryKeyCard } from './RecoveryKeyCard'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => vi.unstubAllGlobals())

const CARD = 'Save your recovery key'
const KEY = 'AAAA-BBBB-CCCC-DDDD'
const POST_KEY = 'POST /api/backups/encryption/recovery-key'
const POST_ACK = 'POST /api/backups/encryption/recovery-key/ack'
const state = (over: Record<string, unknown> = {}) =>
  res({ encrypt: true, key_id: 'k1', recovery_key_saved: false, ...over })
const hid = { hidden: true } as const
const card = () => screen.queryByRole('region', { name: CARD })

test('the card shows while the key is unsaved and disappears only once the server says it was saved', async () => {
  let acked = false
  const f = stubFetch({
    'GET /api/backups/encryption': () => state({ recovery_key_saved: acked }),
    [POST_KEY]: res({ key_id: 'k1', recovery_key: KEY }),
    [POST_ACK]: () => { acked = true; return res({ key_id: 'k1', recovery_key_saved: true }) },
  })
  render(<RecoveryKeyCard />)
  expect(await screen.findByRole('region', { name: CARD })).toBeInTheDocument()
  expect(sent(f, POST_KEY)).toBeUndefined() // the key is not fetched on mount

  await userEvent.click(within(card()!).getByRole('button', { name: 'Show recovery key' }))
  expect(await screen.findByText(KEY)).toBeInTheDocument()

  await userEvent.click(screen.getByRole('checkbox', { name: /saved the recovery key/, ...hid }))
  await userEvent.click(screen.getByRole('button', { name: 'Close', ...hid }))
  expect(sent(f, POST_ACK)?.method).toBe('POST')
  await waitFor(() => expect(card()).not.toBeInTheDocument())
  expect(screen.queryByText(KEY)).not.toBeInTheDocument()
  expect(document.body).not.toHaveTextContent(KEY)
})

test('a local dismissal is not enough: the card stays while the server still reports the key unsaved', async () => {
  stubFetch({
    'GET /api/backups/encryption': state(), // the ack row is not there, whatever the dialog did
    [POST_KEY]: res({ key_id: 'k1', recovery_key: KEY }),
    [POST_ACK]: res({ key_id: 'k1', recovery_key_saved: true }),
  })
  render(<RecoveryKeyCard />)
  await screen.findByRole('region', { name: CARD })
  await userEvent.click(screen.getByRole('button', { name: 'Show recovery key' }))
  await screen.findByText(KEY)
  await userEvent.click(screen.getByRole('checkbox', { name: /saved the recovery key/, ...hid }))
  await userEvent.click(screen.getByRole('button', { name: 'Close', ...hid }))
  await waitFor(() => expect(screen.queryByText(KEY)).not.toBeInTheDocument())
  expect(card()).toBeInTheDocument() // the state is the server's, not a flag the dialog set
})

test('nothing is shown when the key was saved, encryption is off, or the key is missing', async () => {
  for (const s of [state({ recovery_key_saved: true }), state({ encrypt: false }), state({ key_id: null })]) {
    vi.unstubAllGlobals()
    stubFetch({ 'GET /api/backups/encryption': s })
    const { unmount } = render(<RecoveryKeyCard />)
    await waitFor(() => expect(screen.queryByRole('region', { name: CARD })).not.toBeInTheDocument())
    unmount()
  }
})

test('a failed state read shows nothing rather than a prompt it cannot back up', async () => {
  stubFetch({}) // 404, as on a page whose test stubs only its own routes
  render(<RecoveryKeyCard />)
  await waitFor(() => expect(card()).not.toBeInTheDocument())
})
