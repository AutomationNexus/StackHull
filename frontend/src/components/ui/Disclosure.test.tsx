import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { Disclosure } from './Disclosure'

test('is closed at first, and its line says what is inside', () => {
  render(<Disclosure title="Advanced" summary="Timeouts and retries" id="advanced"><p>inside</p></Disclosure>)
  const details = document.getElementById('advanced') as HTMLDetailsElement
  expect(details.open).toBe(false)
  expect(details.querySelector('summary')).toHaveTextContent('AdvancedTimeouts and retries')
  expect(screen.getByText('inside')).not.toBeVisible()
})

test('can start open', () => {
  render(<Disclosure title="Advanced" open><p>inside</p></Disclosure>)
  expect(screen.getByText('inside')).toBeVisible()
})
