import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test } from 'vitest'
import { Field, Input } from './Field'

test('is a textbox with its label and value', () => {
  render(<><label htmlFor="search">Search</label><Input id="search" defaultValue="sonarr" /></>)
  expect(screen.getByRole('textbox', { name: 'Search' })).toHaveValue('sonarr')
})

test('supports the disabled state', () => {
  render(<Input aria-label="Search" disabled />)
  expect(screen.getByRole('textbox', { name: 'Search' })).toBeDisabled()
})

test('supports the error state', () => {
  render(<Input aria-label="Subnet" invalid defaultValue="bad" />)
  expect(screen.getByRole('textbox', { name: 'Subnet' })).toHaveAttribute('aria-invalid', 'true')
})

test('a unit is read out with the field', () => {
  render(<Field label="Keep for" id="keep" help="Older ones go."><Input unit="days" defaultValue="7" /></Field>)
  expect(screen.getByRole('textbox', { name: 'Keep for' })).toHaveAccessibleDescription('Older ones go. days')
})

test('a secret starts hidden; its button shows it and says what it does', async () => {
  render(<Field label="API key" id="key"><Input reveal="API key" copy="Copy API key" value="s3cret" readOnly /></Field>)
  const input = screen.getByLabelText('API key')
  expect(input).toHaveAttribute('type', 'password')
  await userEvent.click(screen.getByRole('button', { name: 'Show API key' }))
  expect(input).toHaveAttribute('type', 'text')
  await userEvent.click(screen.getByRole('button', { name: 'Hide API key' }))
  expect(input).toHaveAttribute('type', 'password')
  expect(screen.getByRole('button', { name: 'Copy API key' })).toBeInTheDocument()
})

test('an error of its own marks and describes the input', () => {
  render(<Input aria-label="Port" error="Not a number." />)
  expect(screen.getByRole('textbox', { name: 'Port' })).toBeInvalid()
  expect(screen.getByRole('textbox', { name: 'Port' })).toHaveAccessibleDescription('Not a number.')
})
