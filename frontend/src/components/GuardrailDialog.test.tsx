import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { GuardrailDialog } from './GuardrailDialog'

const g = [
  { id: 'privileged', detail: 'privileged: true', risk: 'every device on the host' },
  { id: 'cap_add', detail: 'NET_ADMIN', risk: 'wider capabilities' },
]

test('confirm needs every box and returns exactly the ticked ids', async () => {
  const onConfirm = vi.fn()
  render(<GuardrailDialog guardrails={g} onCancel={vi.fn()} onConfirm={onConfirm} />)
  expect(screen.getAllByRole('checkbox')).toHaveLength(2)
  const btn = screen.getByRole('button', { name: 'Confirm and save' })
  await userEvent.click(screen.getByLabelText('cap_add'))
  expect(btn).toBeDisabled()
  await userEvent.click(screen.getByLabelText('privileged'))
  await userEvent.click(btn)
  expect(onConfirm).toHaveBeenCalledWith(['privileged', 'cap_add'])
})

test('Cancel confirms nothing', async () => {
  const onConfirm = vi.fn()
  const onCancel = vi.fn()
  render(<GuardrailDialog guardrails={g} onCancel={onCancel} onConfirm={onConfirm} />)
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(onCancel).toHaveBeenCalled()
  expect(onConfirm).not.toHaveBeenCalled()
})
