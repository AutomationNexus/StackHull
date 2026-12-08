import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { Button } from './Button'
import { EmptyState } from './EmptyState'

test('shows the heading, the explanation and the action', () => {
  render(
    <EmptyState title="No backups yet" action={<Button>Run a backup</Button>}>
      Run one now or wait for the nightly set.
    </EmptyState>,
  )
  expect(screen.getByRole('heading', { level: 3, name: 'No backups yet' })).toBeInTheDocument()
  expect(screen.getByText('Run one now or wait for the nightly set.')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Run a backup' })).toBeInTheDocument()
})

test('needs only a title', () => {
  const { container } = render(<EmptyState title="Nothing here" />)
  expect(container.querySelector('p')).toBeNull()
})
