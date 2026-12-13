import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test } from 'vitest'
import { stepProps } from '../../../test/stepProps'
import { TokenStep } from './TokenStep'

test('the token is kept for the admin step, and the hint names the reissue command', async () => {
  const p = stepProps()
  render(<TokenStep {...p} />)
  expect(screen.getByText('hull setup --issue-token')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Continue' })).toBeDisabled()
  await userEvent.type(screen.getByLabelText('Setup token'), 'fake-token-1')
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(p.shared.token).toBe('fake-token-1')
  expect(p.onDone).toHaveBeenCalled()
})

test('whitespace around a pasted token is trimmed before it is kept', async () => {
  const p = stepProps()
  render(<TokenStep {...p} />)
  await userEvent.type(screen.getByLabelText('Setup token'), '  fake-token-1 ')
  await userEvent.click(screen.getByRole('button', { name: 'Continue' }))
  expect(p.shared.token).toBe('fake-token-1')
})
