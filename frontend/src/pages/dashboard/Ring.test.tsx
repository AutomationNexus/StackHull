/* One dial: a meter with a name and a figure; no figure is an em dash and an empty circle, never "0%". */
import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { Ring } from './Ring'

test('the meter carries the raw value, the figure and the tone', () => {
  const { container } = render(<ul><Ring label="CPU use" title="CPU" value={12.34} tone="warn"><span>8 cores</span></Ring></ul>)
  const meter = screen.getByRole('meter', { name: 'CPU use' })
  expect(meter).toHaveAttribute('aria-valuenow', '12.34')
  expect(meter).toHaveAttribute('aria-valuetext', '12.3%')
  expect(meter).toHaveAttribute('data-tone', 'warn')
  expect(screen.getByText('8 cores')).toBeInTheDocument()
  expect(container.querySelector('.dash-dial-fill')).toHaveAttribute('stroke-dasharray', '34.9 283')
})

test('no figure is a dash and no arc; a figure over 100 fills the circle once', () => {
  const { container, rerender } = render(<ul><Ring label="CPU use" title="CPU" value={null} /></ul>)
  expect(screen.getByRole('meter')).toHaveAttribute('aria-valuetext', '—')
  expect(container.querySelector('.dash-dial-fill')).toBeNull()
  rerender(<ul><Ring label="CPU use" title="CPU" value={140} /></ul>)
  expect(container.querySelector('.dash-dial-fill')).toHaveAttribute('stroke-dasharray', '282.7 283')
})
