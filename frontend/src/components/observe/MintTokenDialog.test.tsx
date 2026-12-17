import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { configureClient } from '../../api/client'
import { res, sentCount, stubFetch } from '../../test/helpers'
import { MintTokenDialog } from './MintTokenDialog'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => { vi.unstubAllGlobals(); configureClient({ onUnauthorized: () => {}, requestReauth: async () => false }) })

const MINT = 'POST /api/observe/agents/pve-a/tokens'
const SECRET = 'hull_push_TEST_value_0123456789'
const minted = res({ id: 3, agent_id: 'pve-a', created_at: '2026-12-17T10:00:00Z', value: SECRET }, 201, { 'Cache-Control': 'no-store' })
const agent = { id: 'pve-a', name: 'Proxmox A' }

function open(routes: Parameters<typeof stubFetch>[0] = { [MINT]: minted }) {
  const f = stubFetch(routes)
  const onClose = vi.fn()
  const onMinted = vi.fn()
  const view = render(<MintTokenDialog agent={agent} onClose={onClose} onMinted={onMinted} />)
  return { f, onClose, onMinted, view }
}

test('it explains the token before minting and sends nothing until asked', () => {
  const { f } = open()
  expect(screen.getByRole('heading', { name: 'Mint a push token for Proxmox A' })).toBeInTheDocument()
  expect(screen.getByText(/shown once/)).toBeInTheDocument()
  expect(screen.queryByLabelText('New push token')).not.toBeInTheDocument()
  expect(sentCount(f, MINT)).toBe(0)
})

test('Cancel closes without minting', async () => {
  const { f, onClose } = open()
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(onClose).toHaveBeenCalledTimes(1)
  expect(sentCount(f, MINT)).toBe(0)
})

test('the token is shown once with a warning and a Copy button, and onMinted carries no value', async () => {
  const writeText = vi.fn(async () => undefined)
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
  const { onMinted } = open()
  await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
  expect(await screen.findByLabelText('New push token')).toHaveValue(SECRET)
  expect(screen.getByLabelText('New push token')).toHaveAttribute('readonly')
  expect(screen.getByText(/This token is shown once/)).toBeInTheDocument()
  expect(onMinted).toHaveBeenCalledWith() // no argument: the value never leaves the dialog
  await userEvent.click(screen.getByRole('button', { name: 'Copy' }))
  expect(writeText).toHaveBeenCalledWith(SECRET)
  expect(await screen.findByText('Copied.')).toBeInTheDocument()
})

test('a clipboard that refuses says to copy by hand, and the token stays selectable', async () => {
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: vi.fn(async () => { throw new Error('denied') }) } })
  open()
  await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Copy' }))
  expect(await screen.findByText('Could not copy; select the token and copy it by hand.')).toBeInTheDocument()
  expect(screen.getByLabelText('New push token')).toHaveValue(SECRET)
})

test('Done forgets the token: it is gone from the page and a new dialog starts empty', async () => {
  const { onClose, view } = open()
  await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
  await screen.findByLabelText('New push token')
  await userEvent.click(screen.getByRole('button', { name: 'Done' }))
  expect(onClose).toHaveBeenCalledTimes(1)
  expect(screen.queryByDisplayValue(SECRET)).not.toBeInTheDocument()
  expect(screen.queryByLabelText('New push token')).not.toBeInTheDocument()
  view.unmount()
  render(<MintTokenDialog agent={agent} onClose={() => {}} onMinted={() => {}} />)
  expect(screen.queryByLabelText('New push token')).not.toBeInTheDocument()
  expect(document.body).not.toHaveTextContent(SECRET)
})

test('Escape closes the dialog and forgets the token', async () => {
  const { onClose } = open()
  await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
  await screen.findByLabelText('New push token')
  const dialog = screen.getByRole('dialog')
  act(() => { dialog.dispatchEvent(new Event('cancel', { cancelable: true })) })
  expect(onClose).toHaveBeenCalledTimes(1)
  expect(screen.queryByDisplayValue(SECRET)).not.toBeInTheDocument()
})

test('a sign-in that is not recent is confirmed through the shared re-auth path, then the mint is retried', async () => {
  let calls = 0
  const requestReauth = vi.fn(async () => true)
  configureClient({ onUnauthorized: () => {}, requestReauth })
  open({
    [MINT]: (() => (++calls === 1 ? res({ code: 'reauth_required', message: 'confirm your password' }, 403) : minted)) as never,
  })
  await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
  expect(await screen.findByLabelText('New push token')).toHaveValue(SECRET)
  expect(requestReauth).toHaveBeenCalledTimes(1)
  expect(calls).toBe(2)
})

test('a cancelled password confirmation shows the reason and no token', async () => {
  configureClient({ onUnauthorized: () => {}, requestReauth: async () => false })
  const { onMinted } = open({ [MINT]: res({ code: 'reauth_required', message: 'confirm your password' }, 403) })
  await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Re-authentication was cancelled')
  expect(screen.queryByLabelText('New push token')).not.toBeInTheDocument()
  expect(onMinted).not.toHaveBeenCalled()
})

test('a refused mint shows the API text and can be tried again', async () => {
  open({ [MINT]: res({ code: 'conflict', message: 'this agent already holds 3 live tokens; revoke one first' }, 409) })
  await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('already holds 3 live tokens')
  expect(screen.getByRole('button', { name: 'Mint token' })).toBeEnabled()
})
