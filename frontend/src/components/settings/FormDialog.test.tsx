import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { FormDialog } from './FormDialog'

const props = { title: 'Add registry', submitLabel: 'Save', onSubmit: () => {}, onCancel: () => {}, children: <input aria-label="Host" /> }

test('the dialog and its form carry the title, and submitting calls back once', async () => {
  const onSubmit = vi.fn()
  render(<FormDialog {...props} description="Images are pulled with it." onSubmit={onSubmit} />)
  expect(screen.getByRole('dialog', { name: 'Add registry' })).toBeInTheDocument()
  expect(screen.getByRole('form', { name: 'Add registry' })).toBeInTheDocument()
  expect(screen.getByText('Images are pulled with it.')).toBeInTheDocument()
  await userEvent.type(screen.getByLabelText('Host'), 'x{Enter}')
  expect(onSubmit).toHaveBeenCalledTimes(1)
})

test('an error shows in the open dialog, and Cancel leaves', async () => {
  const onCancel = vi.fn()
  render(<FormDialog {...props} error="Refused." onCancel={onCancel} />)
  expect(screen.getByRole('alert')).toHaveTextContent('Refused.')
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(onCancel).toHaveBeenCalled()
})

test('while busy or not allowed, the button does nothing', () => {
  const { rerender } = render(<FormDialog {...props} busy />)
  expect(screen.getByRole('button', { name: 'Save' })).toHaveAttribute('aria-busy', 'true')
  rerender(<FormDialog {...props} submitDisabled />)
  expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
})

test('while its request runs, neither Cancel nor Escape leaves', () => {
  const onCancel = vi.fn()
  const { rerender } = render(<FormDialog {...props} busy onCancel={onCancel} />)
  expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled()
  expect(fireEvent(screen.getByRole('dialog'), new Event('cancel', { cancelable: true }))).toBe(false)
  expect(onCancel).not.toHaveBeenCalled()
  rerender(<FormDialog {...props} onCancel={onCancel} />)
  fireEvent(screen.getByRole('dialog'), new Event('cancel', { cancelable: true }))
  expect(onCancel).toHaveBeenCalledTimes(1)
})
