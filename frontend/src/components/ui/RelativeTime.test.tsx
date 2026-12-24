import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { RelativeTime } from './RelativeTime'

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date('2026-01-01T12:00:00Z'))
})
afterEach(() => vi.useRealTimers())

test('shows the exact time on focus and on hover, and hides it again', () => {
  render(<RelativeTime at="2026-01-01T11:55:00Z" />)
  const time = screen.getByText('5 min ago')
  expect(time).toHaveAttribute('dateTime', '2026-01-01T11:55:00Z')
  expect(screen.queryByRole('tooltip')).toBeNull()
  act(() => time.focus())
  expect(screen.getByRole('tooltip', { hidden: true })).toHaveTextContent('2026-01-01 11:55 UTC')
  expect(time.getAttribute('aria-describedby')).toBe(screen.getByRole('tooltip', { hidden: true }).id)
  act(() => time.blur())
  expect(screen.queryByRole('tooltip', { hidden: true })).toBeNull()
  fireEvent.mouseEnter(time.parentElement!)
  expect(screen.getByRole('tooltip', { hidden: true })).toBeInTheDocument()
  fireEvent.keyDown(document, { key: 'Escape' })
  expect(screen.queryByRole('tooltip', { hidden: true })).toBeNull()
})

test('follows the clock', () => {
  render(<RelativeTime at="2026-01-01T11:59:30Z" />)
  expect(screen.getByText('just now')).toBeInTheDocument()
  act(() => { vi.advanceTimersByTime(60_000) })
  expect(screen.getByText('1 min ago')).toBeInTheDocument()
})

test('an absent or odd moment is text, never a guess', () => {
  const { container, rerender } = render(<RelativeTime at={null} />)
  expect(container).toHaveTextContent('never')
  rerender(<RelativeTime at={undefined} empty="not yet" />)
  expect(container).toHaveTextContent('not yet')
  rerender(<RelativeTime at="soon" />)
  expect(container).toHaveTextContent('soon')
})
