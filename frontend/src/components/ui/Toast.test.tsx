import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { Toast, Toasts } from './Toast'

test('a notification is a polite status', () => {
  render(<Toast>Configuration saved.</Toast>)
  expect(screen.getByRole('status')).toHaveTextContent('Configuration saved.')
})

test('a failure is an alert and can be dismissed by name', async () => {
  const onDismiss = vi.fn()
  render(<Toast tone="fail" onDismiss={onDismiss}>Restart failed.</Toast>)
  expect(screen.getByRole('alert')).toHaveAttribute('data-tone', 'fail')
  await userEvent.click(screen.getByRole('button', { name: 'Dismiss notification' }))
  expect(onDismiss).toHaveBeenCalledTimes(1)
})

test('the stack is a labelled region', () => {
  render(<Toasts label="Notifications"><Toast>Saved.</Toast></Toasts>)
  expect(screen.getByRole('region', { name: 'Notifications' })).toContainElement(screen.getByRole('status'))
})
