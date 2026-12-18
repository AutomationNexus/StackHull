import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { configureClient } from '../../api/client'
import { held, res, sentCount, stubFetch } from '../../test/helpers'
import { clearMintCutOff, mintsCutOff } from './mintGuard'
import { MintTokenDialog } from './MintTokenDialog'

beforeEach(() => { document.cookie = 'hull_csrf=tok' })
afterEach(() => { for (const id of mintsCutOff()) clearMintCutOff(id); vi.unstubAllGlobals(); configureClient({ onUnauthorized: () => {}, requestReauth: async () => false }) })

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

test('the progress and copy notices are live regions that are there before they speak', async () => {
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: vi.fn(async () => undefined) } })
  const wait = held(minted)
  open({ [MINT]: wait.route as never })
  const progress = screen.getByRole('status')
  expect(progress).toBeEmptyDOMElement()
  await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
  expect(screen.getByRole('status')).toBe(progress)
  expect(progress).toHaveTextContent('Minting the token')
  await wait.answer()
  const copy = await screen.findByRole('button', { name: 'Copy' })
  const regions = screen.getAllByRole('status')
  await userEvent.click(copy)
  const copied = await screen.findByText('Copied.')
  expect(copied).toHaveAttribute('role', 'status')
  expect(regions).toContain(copied) // it was already there, empty, when the copy happened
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
  expect(await screen.findByText(/already holds 3 live tokens/)).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Mint token' })).toBeEnabled()
})

test('a hub that cannot mint yet (409) is a calm notice with its words, no token, and the dialog closes normally', async () => {
  const { onClose, onMinted } = open({
    [MINT]: res({ code: 'conflict', message: 'the push receiver is not available in this build yet' }, 409),
  })
  await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
  expect(await screen.findByText('the push receiver is not available in this build yet')).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument() // a refusal for now, not a failure
  expect(screen.queryByLabelText('New push token')).not.toBeInTheDocument()
  expect(onMinted).not.toHaveBeenCalled()
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(onClose).toHaveBeenCalledTimes(1)
})

test('while the mint is in flight the dialog cannot be dismissed, and the token still arrives', async () => {
  const wait = held(minted)
  const { onClose } = open({ [MINT]: wait.route })
  await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
  expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled()
  expect(screen.getByRole('status')).toHaveTextContent('Keep this window open')
  // Escape is refused ...
  const cancel = new Event('cancel', { cancelable: true })
  act(() => { screen.getByRole('dialog').dispatchEvent(cancel) })
  expect(cancel.defaultPrevented).toBe(true)
  expect(onClose).not.toHaveBeenCalled()
  // ... and so is a browser that closes the modal anyway: it is opened again
  const dialog = screen.getByRole('dialog') as HTMLDialogElement
  dialog.removeAttribute('open')
  act(() => { dialog.dispatchEvent(new Event('close')) })
  expect(dialog.open).toBe(true)
  expect(onClose).not.toHaveBeenCalled()

  await wait.answer()
  expect(await screen.findByLabelText('New push token')).toHaveValue(SECRET)
  expect(onClose).not.toHaveBeenCalled()
  await userEvent.click(screen.getByRole('button', { name: 'Done' }))
  expect(onClose).toHaveBeenCalledTimes(1)
})

test('once the token is shown (nothing in flight) Escape closes as before', async () => {
  const { onClose } = open()
  await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
  await screen.findByLabelText('New push token')
  const cancel = new Event('cancel', { cancelable: true })
  act(() => { screen.getByRole('dialog').dispatchEvent(cancel) })
  expect(cancel.defaultPrevented).toBe(false)
  expect(onClose).toHaveBeenCalledTimes(1)
})

test('leaving mid-mint records the cut-off, and the late answer neither clears it nor reports a mint', async () => {
  const wait = held(minted)
  const { onMinted, onClose, view } = open({ [MINT]: wait.route as never })
  await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
  expect(await screen.findByRole('status')).toHaveTextContent('Minting the token')
  view.unmount() // the route changes away with the request in flight
  expect(mintsCutOff()).toEqual(['pve-a'])
  await wait.answer() // the hub made the token, and nobody can see it
  await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
  expect(mintsCutOff()).toEqual(['pve-a'])
  expect(onMinted).not.toHaveBeenCalled()
  expect(onClose).not.toHaveBeenCalled()
  expect(document.body).not.toHaveTextContent(SECRET)
})

test('a mint that is shown and copied, and a dialog closed by the user, leave no cut-off', async () => {
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: vi.fn(async () => undefined) } })
  const { view } = open()
  await userEvent.click(screen.getByRole('button', { name: 'Mint token' }))
  await userEvent.click(await screen.findByRole('button', { name: 'Copy' }))
  expect(await screen.findByText('Copied.')).toBeInTheDocument()
  view.unmount()
  expect(mintsCutOff()).toEqual([])
})
