import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { Input } from './Field'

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
