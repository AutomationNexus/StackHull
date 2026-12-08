import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { StatusDot } from './Badge'

test('is hidden from assistive tech without a label', () => {
  const { container } = render(<StatusDot tone="warn" />)
  const dot = container.querySelector('.dot')
  expect(dot).toHaveAttribute('aria-hidden', 'true')
  expect(dot).toHaveAttribute('data-tone', 'warn')
})

test('is a named image when it has a label', () => {
  render(<StatusDot tone="fail" label="Failed" />)
  expect(screen.getByRole('img', { name: 'Failed' })).toHaveAttribute('data-tone', 'fail')
})
