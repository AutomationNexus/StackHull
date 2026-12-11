/* The page shown while the session probe gets no answer: it says so, never offers the sign-in form, and Retry
   probes again. The routes that choose this page over the sign-in redirect are covered in auth/unreachable.test.tsx. */
import { act, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { renderAt } from '../test/render'
import { ServerUnreachable } from './ServerUnreachable'

/** A refresh whose answer the test releases by hand. */
function pendingRefresh() {
  const waiting: (() => void)[] = []
  const refresh = vi.fn(() => new Promise<void>((resolve) => { waiting.push(resolve) }))
  return { refresh, answer: () => act(async () => { waiting.splice(0).forEach((r) => r()) }) }
}

test('says the server cannot be reached and offers Retry, with no sign-in form', () => {
  renderAt(<ServerUnreachable />, '/', '*', { status: 'unreachable' })
  expect(screen.getByRole('heading', { level: 1, name: 'Cannot reach the server' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Retry' })).toBeEnabled()
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
  expect(screen.queryByText(/sign in/i)).not.toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
})

test('Retry probes the session once and is busy until the answer arrives', async () => {
  const { refresh, answer } = pendingRefresh()
  renderAt(<ServerUnreachable />, '/', '*', { status: 'unreachable', refresh })
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(refresh).toHaveBeenCalledTimes(1)
  const retry = screen.getByRole('button', { name: 'Retry' })
  expect(retry).toHaveAttribute('aria-busy', 'true')
  expect(retry).toBeDisabled()
  await answer()
  expect(screen.getByRole('button', { name: 'Retry' })).not.toHaveAttribute('aria-busy', 'true')
})

test('a probe that is still unanswered says so, and the next Retry clears that message while it waits', async () => {
  const { refresh, answer } = pendingRefresh()
  renderAt(<ServerUnreachable />, '/', '*', { status: 'unreachable', refresh })
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
  await answer()
  expect(screen.getByRole('alert')).toHaveTextContent('Still no answer from the server.')
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(refresh).toHaveBeenCalledTimes(2)
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  await answer()
  expect(screen.getByRole('alert')).toHaveTextContent('Still no answer from the server.')
})
