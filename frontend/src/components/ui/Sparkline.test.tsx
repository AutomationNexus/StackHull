import { render } from '@testing-library/react'
import { expect, test } from 'vitest'
import { Sparkline } from './Sparkline'

test('is a decorative svg with an area and a line', () => {
  const { container } = render(<Sparkline data={[1, 4, 2, 6]} />)
  const svg = container.querySelector('svg.spark')
  expect(svg).toHaveAttribute('aria-hidden', 'true')
  expect(svg).toHaveAttribute('focusable', 'false')
  expect(container.querySelector('polygon.area')).toBeInTheDocument()
  expect(container.querySelector('polyline.line')).toBeInTheDocument()
})

test('renders nothing without a series', () => {
  const { container } = render(<Sparkline data={[]} />)
  expect(container.querySelector('svg')).toBeNull()
})
