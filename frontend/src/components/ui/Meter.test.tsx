import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { Meter } from './Meter'

test('is a labelled meter with its range', () => {
  render(<Meter label="Disk /srv" value={81} />)
  const meter = screen.getByRole('meter', { name: 'Disk /srv' })
  expect(meter).toHaveAttribute('aria-valuenow', '81')
  expect(meter).toHaveAttribute('aria-valuemin', '0')
  expect(meter).toHaveAttribute('aria-valuemax', '100')
})

test('clamps the bar and carries its tone', () => {
  const { container } = render(<Meter label="Load" value={150} tone="fail" />)
  expect(container.querySelector('i')).toHaveStyle({ width: '100%' })
  expect(container.querySelector('.meter')).toHaveAttribute('data-tone', 'fail')
})

test('honours a custom range', () => {
  const { container } = render(<Meter label="Slots" value={5} min={0} max={10} />)
  expect(container.querySelector('i')).toHaveStyle({ width: '50%' })
})
