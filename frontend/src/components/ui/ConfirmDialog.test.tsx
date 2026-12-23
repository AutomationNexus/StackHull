import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { ApiError } from '../../api/client'
import { ConfirmDialog } from './ConfirmDialog'

test('asks with a clear verb and runs the action once', async () => {
  const onConfirm = vi.fn()
  const onCancel = vi.fn()
  render(<ConfirmDialog title="Remove this channel?" confirmLabel="Remove channel" onConfirm={onConfirm} onCancel={onCancel}>Its history stays.</ConfirmDialog>)
  expect(screen.getByRole('dialog', { name: 'Remove this channel?' })).toHaveTextContent('Its history stays.')
  await userEvent.click(screen.getByRole('button', { name: 'Remove channel' }))
  expect(onConfirm).toHaveBeenCalledTimes(1)
  expect(onCancel).not.toHaveBeenCalled()
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(onCancel).toHaveBeenCalledTimes(1)
})

test('is busy while the action runs and stays open with the reason when it fails', async () => {
  let fail: (e: Error) => void = () => undefined
  const onConfirm = vi.fn(() => new Promise<void>((_, reject) => { fail = reject }))
  render(<ConfirmDialog title="Restart?" confirmLabel="Restart" onConfirm={onConfirm} onCancel={vi.fn()} />)
  await userEvent.click(screen.getByRole('button', { name: 'Restart' }))
  expect(screen.getByRole('button', { name: 'Restart' })).toHaveAttribute('aria-busy', 'true')
  fail(new ApiError(409, 'conflict', 'A job is running.'))
  expect(await screen.findByRole('alert')).toHaveTextContent('A job is running.')
  expect(screen.getByRole('dialog')).toBeInTheDocument()
})

test('with a phrase the action waits for the typed word', async () => {
  const onConfirm = vi.fn()
  render(<ConfirmDialog title="Erase all?" confirmLabel="Erase" phrase="erase" onConfirm={onConfirm} onCancel={vi.fn()}>No way back.</ConfirmDialog>)
  expect(screen.getByRole('button', { name: 'Erase' })).toBeDisabled()
  await userEvent.type(screen.getByRole('textbox'), 'erase')
  await userEvent.click(screen.getByRole('button', { name: 'Erase' }))
  expect(onConfirm).toHaveBeenCalledTimes(1)
})
