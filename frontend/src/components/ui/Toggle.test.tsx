import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test } from 'vitest'
import { Toggle } from './Field'

test('is a checkbox named by its label', () => {
  render(<Toggle label="Auto-update" defaultChecked />)
  expect(screen.getByRole('checkbox', { name: 'Auto-update' })).toBeChecked()
})

test('Space toggles it', async () => {
  render(<Toggle label="Auto-update" />)
  const box = screen.getByRole('checkbox', { name: 'Auto-update' })
  box.focus()
  await userEvent.keyboard(' ')
  expect(box).toBeChecked()
})

test('a disabled toggle ignores Space and clicks', async () => {
  render(<Toggle label="Shell access" disabled />)
  const box = screen.getByRole('checkbox', { name: 'Shell access' })
  box.focus()
  await userEvent.keyboard(' ')
  await userEvent.click(box)
  expect(box).not.toBeChecked()
})
