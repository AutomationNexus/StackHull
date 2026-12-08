import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { GpuField } from './GpuField'

test('an unavailable mode is disabled with its hint, the rest send a string', async () => {
  const onChange = vi.fn()
  render(<GpuField value="none" errors={{ gpu: ['bad'] }} onChange={onChange}
    modes={{ none: { available: true, hint: null }, dri: { available: true, hint: null }, nvidia: { available: false, hint: 'Install the NVIDIA toolkit' } }} />)
  expect(screen.getByRole('option', { name: 'nvidia' })).toBeDisabled()
  expect(screen.getByText('nvidia: Install the NVIDIA toolkit')).toBeInTheDocument()
  expect(screen.getByRole('alert')).toHaveTextContent('bad')
  await userEvent.selectOptions(screen.getByLabelText('GPU'), 'dri')
  expect(onChange).toHaveBeenCalledWith('dri')
})
