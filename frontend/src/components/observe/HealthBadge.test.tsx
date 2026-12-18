import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { DASH } from '../../lib/observe'
import { HealthBadge } from './HealthBadge'

test('a word is shown as it is', () => {
  render(<HealthBadge chip={{ tone: 'ok', text: 'healthy' }} />)
  expect(screen.getByText('healthy')).toBeInTheDocument()
})

test('a dash is hidden from a screen reader and its meaning is read out instead', () => {
  render(<HealthBadge chip={{ tone: undefined, text: DASH, sr: 'no health to report while it is not pushing' }} />)
  expect(screen.getByText(DASH)).toHaveAttribute('aria-hidden', 'true')
  expect(screen.getByText('no health to report while it is not pushing')).toHaveClass('sr-only')
})

test('a dash with no meaning given still reads as not available', () => {
  render(<HealthBadge chip={{ tone: undefined, text: DASH }} dot />)
  expect(screen.getByText('not available')).toHaveClass('sr-only')
})
