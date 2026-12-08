import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { Button } from './Button'
import { X } from './icons'

test('is a button with its accessible name', () => {
  render(<Button>Restart</Button>)
  expect(screen.getByRole('button', { name: 'Restart' })).toHaveAttribute('type', 'button')
})

test('is disabled when asked', () => {
  render(<Button disabled>Remove</Button>)
  expect(screen.getByRole('button', { name: 'Remove' })).toBeDisabled()
})

test('busy keeps the label and reports aria-busy while refusing clicks', () => {
  render(<Button busy>Save</Button>)
  const button = screen.getByRole('button', { name: 'Save' })
  expect(button).toHaveAttribute('aria-busy', 'true')
  expect(button).toBeDisabled()
})

test('an icon-only button takes its name from aria-label and hides the icon', () => {
  const { container } = render(<Button icon={<X />} aria-label="Close" />)
  expect(screen.getByRole('button', { name: 'Close' })).toHaveClass('btn-icon')
  expect(container.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')
})

test('variants map to their classes', () => {
  render(<>
    <Button variant="primary">A</Button>
    <Button variant="danger">B</Button>
    <Button variant="ghost" size="sm" block>C</Button>
  </>)
  expect(screen.getByRole('button', { name: 'A' })).toHaveClass('btn-primary')
  expect(screen.getByRole('button', { name: 'B' })).toHaveClass('btn-danger')
  expect(screen.getByRole('button', { name: 'C' })).toHaveClass('btn-ghost', 'btn-sm', 'btn-block')
})
