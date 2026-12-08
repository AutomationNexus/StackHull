import { render } from '@testing-library/react'
import { expect, test } from 'vitest'
import { Skeleton } from './Skeleton'

test('renders one decorative bar per line at the requested width', () => {
  const { container } = render(<Skeleton lines={2} width="40%" />)
  const bars = container.querySelectorAll('.skeleton')
  expect(bars).toHaveLength(2)
  expect(container.querySelector('.skeleton-lines')).toHaveAttribute('aria-hidden', 'true')
  expect((bars[0] as HTMLElement).style.width).toBe('40%')
})

test('renders a single bar by default', () => {
  const { container } = render(<Skeleton />)
  expect(container.querySelectorAll('.skeleton')).toHaveLength(1)
})
