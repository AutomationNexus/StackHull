import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { Alert } from './Alert'

// role="status" and role="alert" take no name from their contents, so the tone is asserted on the
// element the text sits in.
test('each tone renders in its own tone and announces with the matching politeness', () => {
  render(
    <>
      <Alert tone="ok">Saved.</Alert>
      <Alert tone="warn">The tunnel probe was slow.</Alert>
      <Alert tone="info">A restart is scheduled.</Alert>
      <Alert tone="neutral">Nothing to do.</Alert>
      <Alert tone="fail">The restart failed.</Alert>
    </>,
  )
  const banner = (text: string) => screen.getByText(text).closest('p')!
  expect(banner('Saved.')).toHaveAttribute('role', 'status')
  expect(banner('Saved.')).toHaveAttribute('data-tone', 'ok')
  expect(banner('The tunnel probe was slow.')).toHaveAttribute('role', 'status')
  expect(banner('The tunnel probe was slow.')).toHaveAttribute('data-tone', 'warn')
  expect(banner('A restart is scheduled.')).toHaveAttribute('role', 'status')
  expect(banner('A restart is scheduled.')).toHaveAttribute('data-tone', 'info')
  expect(banner('Nothing to do.')).toHaveAttribute('role', 'status')
  expect(banner('Nothing to do.')).toHaveAttribute('data-tone', 'neutral')
  expect(banner('The restart failed.')).toHaveAttribute('role', 'alert')
  expect(banner('The restart failed.')).toHaveAttribute('data-tone', 'fail')
})

test('the optional label is part of the banner text and an explicit role wins', () => {
  render(<Alert tone="warn" role="alert" label="Tunnel">The probe answered late.</Alert>)
  const alert = screen.getByRole('alert')
  expect(alert).toHaveTextContent('Tunnel The probe answered late.')
  expect(alert).toHaveAttribute('data-tone', 'warn')
})
