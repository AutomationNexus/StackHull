import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { Field, Select } from './Field'

const OPTIONS = [
  { value: 'routed', label: 'Routed prefix' },
  { value: 'off', label: 'Off' },
]

test('is a labelled combobox with its options', () => {
  render(
    <Field label="IPv6 mode" id="v6">
      <Select options={OPTIONS} defaultValue="routed" />
    </Field>,
  )
  const select = screen.getByRole('combobox', { name: 'IPv6 mode' })
  expect(select).toHaveValue('routed')
  expect(screen.getByRole('option', { name: 'Off' })).toBeInTheDocument()
})

test('a disabled select cannot change', () => {
  render(<Select aria-label="Mode" disabled options={OPTIONS} />)
  expect(screen.getByRole('combobox', { name: 'Mode' })).toBeDisabled()
})

test('an error marks it invalid', () => {
  render(<Field label="Mode" id="mode" error="Pick one."><Select options={OPTIONS} /></Field>)
  expect(screen.getByRole('combobox', { name: 'Mode' })).toHaveAttribute('aria-invalid', 'true')
})
