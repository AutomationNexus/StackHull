import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { Setting } from './Setting'

test('the label names the input and a change reports the new value', async () => {
  const onChange = vi.fn()
  render(<Setting label="Data root" value="" onChange={onChange} />)
  const input = screen.getByLabelText('Data root')
  expect(input).toBeEnabled()
  expect(input).not.toHaveAttribute('aria-describedby')
  await userEvent.type(input, 'x')
  expect(onChange).toHaveBeenCalledWith('x')
})

test('a read-only setting is disabled and describes itself with the API reason', () => {
  render(<Setting label="Config root" value="/srv/hull/config" reason="Apps are installed." onChange={() => {}} />)
  const input = screen.getByLabelText('Config root')
  expect(input).toBeDisabled()
  expect(input).toHaveAccessibleDescription('Apps are installed.')
})
